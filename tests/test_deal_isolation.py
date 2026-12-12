import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from test_deal_parsers import DAY, SAMPLES, config

from crawler.runtime.deals import collect, select_rows
from crawler.sources.deals import DealError
from crawler.sources.deals.adapter import isolated
from crawler.sources.deals.worker import execute


def job(site):
    return {"site": site, "snapshot": DAY, "limit": 50, "url": config(site)["input"]["source"]["news_url"]}


def fixture_response(status, content="", headers=None):
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers or {})
    response._content = content.encode()
    response._content_consumed = True
    return response


class TestWorker(unittest.TestCase):
    def test_refusals_and_layout_have_different_errors_no_retries(self):
        cases = [
            (403, "Unauthorized", "access_denied"),
            (429, "", "rate_limited"),
            (200, "<script>new TencentCaptcha('a')</script>", "challenge"),
            (200, "正在加载…<button>重新加载</button>", "dynamic_page"),
            (200, "<h1>A different layout</h1>", "layout_changed"),
            (200, "", "empty_response"),
            (503, "temporarily unavailable", "http_error"),
        ]
        for status, body, error in cases:
            with (
                self.subTest(status=status, code=error),
                patch(
                    "requests.Session.get", return_value=fixture_response(status, body, {"Retry-After": "60"})
                ) as get,
            ):
                data = execute(job("manmanbuy"))["error"]
                self.assertEqual(data["code"], error)
                self.assertEqual(data["http_status"], status)
                self.assertEqual(get.call_count, 1)

    def test_one_site_recovers_a_transient_error(self):
        responses = [fixture_response(503), fixture_response(200, SAMPLES["manmanbuy"])]
        with patch("requests.Session.get", side_effect=responses), patch("time.sleep"):
            result = execute(job("manmanbuy"))
            self.assertEqual(result["info"]["attempts"], 2)
            self.assertEqual(len(result["rows"]), 1)

    def test_actual_subprocess_refuses_unexpected_target_before_network(self):
        bad = {**job("smzdm"), "url": "https://unrelated.invalid/foo"}
        with self.assertRaisesRegex(DealError, "unexpected_host"):
            isolated(bad)

    def test_redirect_host_is_checked_before_following(self):
        with patch(
            "requests.Session.get",
            return_value=fixture_response(302, headers={"Location": "https://unrelated.invalid/path"}),
        ) as get:
            self.assertEqual(execute(job("smzdm"))["error"]["code"], "unexpected_host")
            self.assertEqual(get.call_count, 1)

    def test_bounded_response_and_redacted_parse_failure(self):
        with (
            patch("requests.Session.get", return_value=fixture_response(200, "a" * 100)),
            patch("crawler.sources.deals.sites.manmanbuy.MAX_BYTES", 10, create=True),
        ):
            self.assertEqual(execute(job("manmanbuy"))["error"]["code"], "response_too_large")
        with (
            patch("crawler.sources.deals.worker.download", return_value=b"{}"),
            patch("crawler.sources.deals.sites.epic_free.parse", side_effect=ValueError("private response")),
        ):
            err = execute(job("epic_free"))["error"]
            self.assertEqual((err["code"], err["stage"]), ("parser_error", "parse"))
            self.assertIn("frames", err)
            self.assertNotIn("private response", json.dumps(err))

    def test_timeout_and_crash_are_bounded_without_inheriting_secrets(self):
        with (
            patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": "secret", "GH_MODELS_TOKEN": "secret"}),
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["worker"], 35)) as run,
            self.assertRaisesRegex(DealError, "wall_timeout"),
        ):
            isolated(job("v2ex"))
        self.assertNotIn("SUPABASE_SERVICE_ROLE_KEY", run.call_args.kwargs["env"])
        self.assertNotIn("GH_MODELS_TOKEN", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.kwargs["timeout"], 35)
        with (
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], -9)),
            self.assertRaisesRegex(DealError, "worker_exit"),
        ):
            isolated(job("v2ex"))

    def test_invalid_config_does_not_dispatch_arbitrary_code(self):
        cfg = config("meituan")
        cfg["input"]["source"]["metadata"]["catalog_id"] = "S02"
        with (
            patch("crawler.sources.deals.adapter.isolated") as child,
            tempfile.TemporaryDirectory() as d,
            redirect_stdout(io.StringIO()),
        ):
            result = collect([cfg], DAY, Path(d) / "log")
        child.assert_not_called()
        self.assertEqual(result["sites"][0]["code"], "config_mismatch")


class TestBatch(unittest.TestCase):
    def test_only_selected_unarchived_deals(self):
        row = config("meituan")
        other = config("yangmaodui")
        candidates = [
            row,
            other,
            dict(row, enabled=False),
            dict(row, archived_at="2026-12-01"),
            dict(row, sub_source_type="normal_blog"),
        ]
        self.assertEqual(select_rows(candidates), [row, other])
        self.assertEqual(select_rows(candidates, "deals_yangmaodui"), [other])
        with self.assertRaises(ValueError):
            select_rows(candidates, "deals_missing")
        with self.assertRaises(ValueError):
            select_rows(candidates, " , ")

    def test_partial_run_retains_successes_and_one_diagnostic_per_source(self):
        client = MagicMock()
        client.create_scrape_run.return_value = "run"

        def create(payload):
            if payload["sub_source_type"] == "deals_cib":
                raise RuntimeError("db secret")
            return payload["sub_source_type"]

        def process(request):
            if request["site"] == "smzdm":
                raise DealError("wall_timeout", "discover", "timeout")
            if request["site"] == "jd_guides":
                raise DealError("challenge", "fetch", "challenge", http_status=200)
            return execute(request)

        def write(name, args):
            self.assertEqual(name, "octp_record_observations")
            if args["p_rows"][0]["sub_source_type"] == "deals_v2ex":
                raise RuntimeError("write secret")
            return len(args["p_rows"])

        def fixture_download(site, url, info):
            return SAMPLES[info["parser"]].encode()

        client.create_scrape_task.side_effect = create
        client.rpc.side_effect = write
        rows = [config(k) for k in ("smzdm", "jd_guides", "cib", "v2ex", "manmanbuy", "yangmaodui")]
        rows.append(dict(config("appinn"), input="bad input"))
        with (
            tempfile.TemporaryDirectory() as directory,
            redirect_stdout(io.StringIO()),
            patch("crawler.sources.deals.adapter.isolated", side_effect=process),
            patch("crawler.sources.deals.worker.download", side_effect=fixture_download),
        ):
            path = Path(directory) / "diag.jsonl"
            result = collect(rows, DAY, path, client=client)
            lines = path.read_text().splitlines()
        self.assertEqual(len(lines), 7)
        self.assertNotIn("secret", "".join(lines))
        self.assertEqual((result["failed"], result["written"]), (5, 2))
        self.assertEqual(client.update_scrape_run.call_args.args[1]["status"], "partial")
        reports = {r["sub_source_type"]: r for r in result["sites"]}
        self.assertEqual(reports["deals_manmanbuy"]["written"], 1)
        self.assertEqual(reports["deals_yangmaodui"]["written"], 1)
        self.assertEqual(reports["deals_cib"]["code"], "create_task_error")
        self.assertEqual(reports["deals_v2ex"]["code"], "sink_error")
        self.assertEqual(reports["deals_smzdm"]["code"], "wall_timeout")
        self.assertEqual(reports["deals_appinn"]["code"], "validate_config_error")
        tasks = {c.args[0]: c.args[1] for c in client.update_scrape_task.call_args_list}
        self.assertEqual(tasks["deals_jd_guides"]["error_logs"][0]["http_status"], 200)
        self.assertEqual(tasks["deals_manmanbuy"]["error_logs"], [])
        client.upsert_scraper_state.assert_not_called()

    def test_failed_task_log_cannot_erase_results_or_suppress_other_sources(self):
        client = MagicMock()
        client.create_scrape_run.return_value = "run"
        client.create_scrape_task.side_effect = lambda r: r["sub_source_type"]
        client.rpc.return_value = 1

        def fail_one(sub, _meta):
            if sub == "deals_manmanbuy":
                raise OSError("Simulated log failure")

        client.update_scrape_task.side_effect = fail_one
        with (
            tempfile.TemporaryDirectory() as directory,
            redirect_stdout(io.StringIO()),
            patch("crawler.sources.deals.adapter.isolated", side_effect=execute),
            patch(
                "crawler.sources.deals.worker.download",
                side_effect=lambda _, url, info: SAMPLES[info["parser"]].encode(),
            ),
        ):
            summary = collect(
                [config("manmanbuy"), config("meituan")], DAY, Path(directory) / "events", client=client
            )
            reports = {r["parser"]: r for r in summary["sites"]}
            self.assertEqual(reports["manmanbuy"]["code"], "update_task_error")
            self.assertEqual(reports["meituan"]["status"], "success")
            self.assertEqual(summary["written"], 2)
            self.assertEqual(len((Path(directory) / "events").read_text().splitlines()), 2)
