from __future__ import annotations

import argparse
import os
import unittest
from unittest.mock import patch

from crawler.core.contracts import ScrapeTaskResult
from crawler.runtime import global_scrape


def _row(sub: str, enabled: bool, archived: bool = False) -> dict:
    return {
        "id": f"id-{sub}", "name": sub, "scraper": "twitter_feed", "enabled": enabled, "priority": 100,
        "source_type": "social", "sub_source_type": sub, "item_type": "post", "input_schema_version": 1,
        "input": {"source": {}, "fetch": {}, "filters": {}, "enrich": []},
        "archived_at": "2026-10-16T00:00:00Z" if archived else None,
    }


class FakeClient:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.runs: list[dict] = []
        self.states: list[dict] = []
        self.checks = []
        self.creators = [{"platform": "x", "creator_key": "x-demo", "account": "Demo"}]

    def rpc(self, name, payload):
        self.checks.append((name, payload["p_checks"]))
        return len(payload["p_checks"])

    def fetch_enabled_config_rows(self):
        return [r for r in self.rows if r["enabled"]]

    def fetch_config_rows(self):
        return list(self.rows)

    def create_scrape_run(self, payload):
        return "run-1"

    def update_scrape_run(self, run_id, payload):
        self.runs.append(payload)

    def create_scrape_task(self, payload):
        return "task-1"

    def update_scrape_task(self, task_id, payload):
        pass

    def fetch_scraper_state(self, config_id):
        return {}

    def read_x_windows(self, config_id):
        return ()

    def upsert_scraper_state(self, payload):
        self.states.append(payload)


def _args(**overrides) -> argparse.Namespace:
    args = global_scrape.build_parser().parse_args([])
    args.output = ""
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


class RuntimeTest(unittest.TestCase):
    def _run(self, client: FakeClient, **overrides):
        ran: list[str] = []

        def fake_run_config(config, date, **kwargs):
            ran.append(config["sub_source_type"])
            return ScrapeTaskResult(rows=[], items_discovered=0, items_filtered=0, items_enriched=0, state={"feed_cursor": "c"})

        class FakeSupabaseOutput:
            def __init__(self, client):
                pass

            def write(self, rows):
                return len(rows)

        with patch.object(global_scrape.SupabaseRestClient, "from_env", return_value=client), \
                patch("infra.feed_creators.active_creators", return_value=client.creators), \
                patch.object(global_scrape, "run_config", side_effect=fake_run_config), \
                patch.object(global_scrape, "SupabaseOutput", FakeSupabaseOutput):
            code = global_scrape.run_global_scrape(_args(**overrides))
        return code, ran

    def test_include_disabled_runs_the_named_disabled_config_but_never_archived_ones(self) -> None:
        client = FakeClient([_row("x_feed_accounts", False), _row("old", False, archived=True), _row("other", True)])
        code, ran = self._run(client, only="x_feed_accounts,old", include_disabled=True)
        self.assertEqual((code, ran), (0, ["x_feed_accounts"]))

    def test_disabled_configs_are_not_run_without_the_switch(self) -> None:
        client = FakeClient([_row("x_feed_accounts", False)])
        code, ran = self._run(client, only="x_feed_accounts")
        self.assertEqual((code, ran), (0, []))

    def test_include_disabled_requires_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "needs --only"):
            self._run(FakeClient([]), include_disabled=True)

    def test_daily_receipt_only_covers_the_full_daily_schedule(self):
        daily = dict(_row("test_daily", True), collection_schedule="daily")
        client = FakeClient([daily, _row("hourly_feed", True)])
        _, selected = self._run(client, schedule="daily", write_supabase=True)
        self.assertEqual(selected, ["test_daily"])
        self.assertEqual(client.runs[-1]["summary"]["channels"], selected)
        self.assertTrue(client.runs[-1]["summary"]["write_supabase"])
        with self.assertRaises(ValueError):
            self._run(client, schedule="daily", only="test_daily")
        self._run(client, schedule="daily")
        self.assertFalse(client.runs[-1]["summary"]["write_supabase"])

    def test_invalid_deal_row_cannot_break_daily_or_next_manual_source(self):
        bad = dict(_row("deals_smzdm", True), scraper="ai_blog", input="malformed")
        normal = dict(_row("normal", True), collection_schedule="daily")
        client = FakeClient([bad, normal])
        self.assertEqual(self._run(client, schedule="daily"), (0, ["normal"]))
        self.assertEqual(client.runs[-1]["status"], "success")
        self.assertEqual(self._run(client), (0, ["normal"]))
        self.assertEqual(client.runs[-1]["status"], "partial")

    def test_x_local_read_by_default_for_x_and_fitness_sources(self):
        client = FakeClient([
            _row("x_feed_accounts", True),
            dict(_row("fitness_photo_creators", True), scraper="fitness_photos"),
            dict(_row("news", True), scraper="rss"),
        ])
        windows = ({"kind": "feed"},)
        with patch.object(
                client, "read_x_windows", return_value=windows) as read, patch.object(
                global_scrape.SupabaseRestClient, "from_env", return_value=client), patch(
                "infra.feed_creators.active_creators", return_value=[]), patch.object(
                global_scrape, "run_config", return_value=ScrapeTaskResult(rows=[], items_discovered=0,
                    items_filtered=0, items_enriched=0, state={})) as run:
            # Non-empty roster for x_feed_accounts and fitness_photo_creators
            with patch("crawler.runtime.global_scrape.configure_feed", return_value=None):
                self.assertEqual(global_scrape.run_global_scrape(_args()), 0)
            self.assertEqual([c.args[0] for c in read.call_args_list], ["id-x_feed_accounts", "id-fitness_photo_creators"])
            self.assertEqual([c.kwargs["local_windows"] for c in run.call_args_list], [windows, windows, ()])
            read.reset_mock()
            with patch.dict(os.environ, {"OCTP_X_LOCAL": "0"}), patch("crawler.runtime.global_scrape.configure_feed", return_value=None):
                self.assertEqual(global_scrape.run_global_scrape(_args()), 0)
            read.assert_not_called()

    def test_x_receipt_read_failure_fails_cleanly(self):
        client = FakeClient([_row("x_feed_accounts", True)])
        with patch.object(client, "read_x_windows", side_effect=TimeoutError("receipt unavailable")):
            with self.assertRaisesRegex(TimeoutError, "receipt unavailable"):
                self._run(client, write_supabase=True)
            self.assertEqual(client.states, [])
            self.assertEqual(client.runs[-1]["status"], "failed")

    def test_no_enabled_accounts_does_not_fall_back_to_old_config(self):
        client = FakeClient([_row("x_feed_accounts", True)])
        client.creators = []
        self.assertEqual(self._run(client, write_supabase=True), (0, []))
        self.assertEqual((client.checks, client.states), ([], []))

    def test_state_only_advances_when_rows_reach_supabase(self) -> None:
        client = FakeClient([_row("x_feed_accounts", True)])
        self._run(client, only="x_feed_accounts")
        self.assertEqual(client.checks, [])
        self.assertEqual(client.states, [], "a JSONL-only run must not move the cursor")
        self._run(client, only="x_feed_accounts", write_supabase=True)
        self.assertEqual(client.checks, [("octp_record_feed_checks", [{"key": "x-demo", "error": None, "posts": 0}])])
        self.assertEqual(client.states[0]["state"], {"feed_cursor": "c"})

    def test_noop_feed_run_preserves_cursor_and_creator_checks(self) -> None:
        client = FakeClient([_row("x_feed_accounts", True)])
        with patch.object(global_scrape.SupabaseRestClient, "from_env", return_value=client), \
                patch("infra.feed_creators.active_creators", return_value=client.creators), \
                patch.object(global_scrape, "run_config", return_value=ScrapeTaskResult(
                    rows=[], items_discovered=0, items_filtered=0, items_enriched=0, state={"feed_cursor": "c", "_noop": True}
                )), patch.object(global_scrape, "SupabaseOutput"):
            code = global_scrape.run_global_scrape(_args(only="x_feed_accounts", write_supabase=True))
        self.assertEqual(code, 0)
        self.assertEqual(client.states, [])
        self.assertEqual(client.checks, [])


if __name__ == "__main__":
    unittest.main()
