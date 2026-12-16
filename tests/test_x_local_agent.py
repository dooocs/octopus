from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest
from unittest.mock import patch

from scripts import x_local_agent as agent
from scripts.install_x_local import definition


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 16, 21, 50, tzinfo=timezone.utc)
        self.cfg = {"config_id": "x", "version": "1", "slug": "x_feed_accounts",
                    "accounts": ["Al", "Bob"], "keywords": [], "options": {}, "filters": {},
                    "scraper": "twitter_feed", "cursor_at": (self.now - timedelta(hours=5)).isoformat()}

    def test_night_gap_and_schedule(self):
        self.assertEqual(agent.schedule_at(self.now), "feed")
        self.assertEqual(agent.schedule_at(self.now.replace(hour=16,minute=10)), "daily")
        self.assertIsNone(agent.schedule_at(self.now.replace(hour=18)))
        self.assertIsNone(agent.schedule_at(self.now.replace(minute=21)))
        intervals = definition("python3", 1)["StartCalendarInterval"]
        self.assertEqual(len(intervals), 21)
        (window, queries), = agent.make_plan([self.cfg], self.now, "feed", 1)
        self.assertLess(agent.stamp(window["start_at"]), self.now - timedelta(hours=5,minutes=5))
        self.assertIn("from:Al to:Al", queries[1])
        self.assertEqual(agent.stamp(window["end_at"]), self.now)

    def test_daily_keyword_lookback_and_filters(self):
        self.cfg.update(scraper="twitter_twscrape", slug="daily", keywords=["language models"],
                        filters={"min_likes": 145}, options={"max_age_days": 2})
        plan = agent.make_plan([self.cfg], self.now, "daily", 10)
        self.assertEqual(len(plan),2)
        (window, queries), = [p for p in plan if p[0]["kind"] == "keyword"]
        self.assertIn("min_faves:145", queries[0])
        self.assertEqual(agent.stamp(window["start_at"]), self.now - timedelta(days=2))

    def test_ego_report_and_control_status_on_either_stream(self):
        (window, queries), = agent.make_plan([self.cfg], self.now, "feed", 1)
        report = 'OCTP_RESULT {"complete":true,"items":[],"failed":[],"note":"a\u2028b"}\n'
        with patch.object(agent.subprocess, "run") as execute:
            proc = execute.return_value
            proc.returncode = 0
            for proc.stdout, proc.stderr in [("", report), (report, "")]:
                self.assertTrue(agent.collect(window, queries)["complete"])
            proc.stderr = '[8 "Octopus X local" user_control]'
            with self.assertRaises(agent.ManualCheck):
                agent.collect(window, queries)

    def test_partial_window_and_access_block(self):
        (window, queries), = agent.make_plan([self.cfg], self.now, "feed", 1)
        def reply(**kv):
            return "OCTP_RESULT " + json.dumps(kv)
        with patch.object(agent, "browser", side_effect=[
                reply(complete=True,items=[],failed=["al"]), reply(complete=False),
                reply(complete=False,manual=True)]):
            self.assertEqual(agent.collect(window, queries)["targets"], ["Bob"])
            self.assertIsNone(agent.collect(window, queries))
            with self.assertRaises(agent.ManualCheck):
                agent.collect(window, queries)

    def test_queue_retries_without_browser_or_provider(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with patch.object(agent, "rpc", return_value=[]):
            agent.run(db, {}, self.now, "feed", 1, dry_run=True)
        db.execute("insert into pending values ('a', '{}', ?)", (self.now.timestamp()+200,))
        db.commit()
        with patch.object(agent, "rpc", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            agent.flush(db, {}, self.now)
        self.assertEqual(db.execute("select count(*) from pending").fetchone()[0],1)
        with patch.object(agent, "rpc") as rpc:
            agent.flush(db, {}, self.now)
            agent.flush(db, {}, self.now)
            rpc.assert_called_once()
