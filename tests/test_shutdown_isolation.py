import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from test_shutdown_parsers import DAY, SAMPLES, config_for

from crawler.runtime.shutdowns import collect, resolve_config_rows, select_rows
from crawler.sources.shutdowns import ShutdownError
from crawler.sources.shutdowns.adapter import isolated
from crawler.sources.shutdowns.worker import execute, parse_bytes


def job(site: str) -> dict:
    return {"site": site, "snapshot": DAY, "limit": 60, "url": config_for(site)["input"]["source"]["news_url"]}


class TestShutdownWorkerIsolation(unittest.TestCase):
    def test_actual_subprocess_refuses_unexpected_host_before_network(self):
        bad = {**job("ithome"), "url": "https://unrelated.invalid/rss"}
        with self.assertRaisesRegex(ShutdownError, "unexpected_host"):
            isolated(bad)

    def test_challenge_and_empty_and_bad_json_codes(self):
        import crawler.sources.shutdowns.sites.killedbyai as site_mod

        info = {}
        with self.assertRaisesRegex(ShutdownError, "empty_response"):
            parse_bytes(site_mod, job("killedbyai")["url"], b"   ", DAY, 50, info)
        with self.assertRaisesRegex(ShutdownError, "challenge"):
            parse_bytes(
                site_mod,
                job("killedbyai")["url"],
                b"<title>Just a moment</title><script>TencentCaptcha</script>",
                DAY,
                50,
                info,
            )
        with self.assertRaisesRegex(ShutdownError, "invalid_json"):
            parse_bytes(site_mod, job("killedbyai")["url"], b"<html>not json</html>", DAY, 50, info)

    def test_redacted_parser_failure_never_leaks_exception_message(self):
        with (
            patch("crawler.sources.shutdowns.worker.download", return_value=b"[]"),
            patch("crawler.sources.shutdowns.sites.killedbyai.parse", side_effect=ValueError("secret body")),
        ):
            err = execute(job("killedbyai"))["error"]
            self.assertEqual((err["code"], err["stage"]), ("parser_error", "parse"))
            self.assertIn("frames", err)
            self.assertNotIn("secret body", json.dumps(err))

    def test_timeout_and_crash_do_not_inherit_secrets(self):
        with (
            patch.dict(
                os.environ,
                {"SUPABASE_SERVICE_ROLE_KEY": "secret-db", "DEEPSEEK_API_KEY": "secret-llm"},
            ),
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["worker"], 35)) as run,
            self.assertRaisesRegex(ShutdownError, "wall_timeout"),
        ):
            isolated(job("ithome"))
        self.assertNotIn("SUPABASE_SERVICE_ROLE_KEY", run.call_args.kwargs["env"])
        self.assertNotIn("DEEPSEEK_API_KEY", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.kwargs["timeout"], 35)
        with (
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], -9)),
            self.assertRaisesRegex(ShutdownError, "worker_exit"),
        ):
            isolated(job("ithome"))

    def test_config_mismatch_blocks_execution(self):
        cfg = json.loads(json.dumps(config_for("killedbyai")))
        cfg["input"]["source"]["metadata"]["catalog_id"] = "SD99"
        with (
            patch("crawler.sources.shutdowns.adapter.isolated") as child,
            tempfile.TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()),
        ):
            summary = collect([cfg], DAY, Path(tmp) / "diag.jsonl")
        child.assert_not_called()
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["sites"][0]["code"], "config_mismatch")


class TestShutdownBatchRuntime(unittest.TestCase):
    def test_select_rows_and_default_fallback(self):
        r1 = config_for("killedbyai")
        r2 = config_for("ithome")
        candidates = [
            r1,
            r2,
            dict(r1, enabled=False),
            dict(r1, archived_at="2026-12-01"),
            dict(r1, sub_source_type="deals_ithome"),
        ]
        self.assertEqual(select_rows(candidates), [r1, r2])
        self.assertEqual(select_rows(candidates, "shutdowns_ithome"), [r2])
        with self.assertRaises(ValueError):
            select_rows(candidates, "shutdowns_missing")
        # Fallback when DB has no shutdowns_* rows yet
        client = MagicMock()
        client.fetch_enabled_config_rows.return_value = [{"sub_source_type": "deals_ithome", "enabled": True}]
        resolved = resolve_config_rows("shutdowns_killedbyai", client=client)
        self.assertEqual([r["sub_source_type"] for r in resolved], ["shutdowns_killedbyai"])

    def test_partial_run_retains_successes_and_writes_jsonl(self):
        client = MagicMock()
        client.create_scrape_run.return_value = "run-sd-1"
        client.create_scrape_task.side_effect = lambda payload: f"task-{payload['sub_source_type']}"
        client.write_observations.side_effect = lambda rows: len(rows)

        def fake_isolated(req):
            if req["site"] == "36kr":
                raise ShutdownError("wall_timeout", "discover", "timeout")
            return execute(req)

        def fake_download(site_mod, url, info):
            key = site_mod.__name__.rsplit(".", 1)[-1]
            return SAMPLES["36kr" if key == "kr36" else key].encode("utf-8")

        rows = [config_for("killedbyai"), config_for("ithome"), config_for("36kr")]
        with (
            patch("crawler.sources.shutdowns.adapter.isolated", side_effect=fake_isolated),
            patch("crawler.sources.shutdowns.worker.download", side_effect=fake_download),
            tempfile.TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()),
        ):
            diag = Path(tmp) / "diagnostics.jsonl"
            items = Path(tmp) / "raw_items.jsonl"
            summary = collect(rows, DAY, diag, items_output=items, client=client, workers=2)
            self.assertEqual(summary["configs"], 3)
            self.assertEqual(summary["failed"], 1)
            self.assertEqual(summary["items"], 2)
            self.assertEqual(summary["written"], 2)
            self.assertEqual(len(diag.read_text(encoding="utf-8").splitlines()), 3)
            written_items = [json.loads(line) for line in items.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(written_items), 2)
            self.assertEqual(
                {it["sub_source_type"] for it in written_items},
                {"shutdowns_killedbyai", "shutdowns_ithome"},
            )
        final_update = client.update_scrape_run.call_args.args[1]
        self.assertEqual(final_update["status"], "partial")


if __name__ == "__main__":
    unittest.main()
