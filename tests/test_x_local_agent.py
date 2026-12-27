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
        # 2026-12-17 05:00 Asia/Shanghai == 2026-12-16 21:00 UTC
        self.now = datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)
        self.cfg = {"config_id": "x", "version": "1", "slug": "x_feed_accounts",
                    "accounts": ["Al", "Bob"], "keywords": [], "options": {}, "filters": {},
                    "scraper": "twitter_feed", "cursor_at": (self.now - timedelta(hours=5)).isoformat()}

    def test_four_daily_slots_wake_catchup_and_morning_bundle(self):
        self.assertEqual(agent.schedule_at(self.now), "morning")
        self.assertEqual(agent.schedule_at(self.now.replace(hour=1, minute=0)), "feed")   # 09:00 CST
        self.assertEqual(agent.schedule_at(self.now.replace(hour=4, minute=0)), "feed")   # 12:00 CST
        self.assertEqual(agent.schedule_at(self.now.replace(hour=13, minute=5)), "feed")  # 21:05 CST
        self.assertIsNone(agent.schedule_at(self.now.replace(hour=16, minute=10)))        # 00:10 CST
        self.assertIsNone(agent.schedule_at(self.now.replace(hour=0, minute=0)))          # 08:00 CST
        intervals = definition("python3", 60)["StartCalendarInterval"]
        self.assertEqual(
            intervals,
            [{"Hour": 5, "Minute": 0}, {"Hour": 9, "Minute": 0}, {"Hour": 12, "Minute": 0}, {"Hour": 21, "Minute": 0}],
        )
        (window, queries), = agent.make_plan([self.cfg], self.now, "feed", 60)
        self.assertLess(agent.stamp(window["start_at"]), self.now - timedelta(hours=5, minutes=5))
        self.assertIn("from:Al to:Al", queries[1])
        self.assertEqual(agent.stamp(window["end_at"]), self.now)

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        # Wake-from-sleep at 10:15 CST (02:15 UTC) after missing 05:00 & 09:00 runs morning catch-up once.
        wake_1015 = datetime(2026, 12, 17, 2, 15, tzinfo=timezone.utc)
        self.assertEqual(agent.resolve_schedule(db, wake_1015), "morning")
        seen_phases = []
        with patch.object(agent, "flush"), patch.object(agent, "PHASE_PAUSE_SECONDS", 0), patch.object(
            agent, "run_phase", side_effect=lambda *args, **kwargs: seen_phases.append(args[3])
        ):
            agent.run(db, {}, wake_1015, "morning", 60, dry_run=False)
        self.assertEqual(seen_phases, ["instagram", "feed", "daily"])
        # Subsequent non-slot wake at 10:40 CST skips duplicate run, while 12:00 CST runs feed.
        self.assertIsNone(agent.resolve_schedule(db, datetime(2026, 12, 17, 2, 40, tzinfo=timezone.utc)))
        self.assertEqual(agent.resolve_schedule(db, datetime(2026, 12, 17, 4, 5, tzinfo=timezone.utc)), "feed")

    def test_instagram_plan_and_collection(self):
        ig_cfg = {
            "config_id": "fit-1",
            "version": "v1",
            "slug": "fitness_photo_creators",
            "scraper": "fitness_photos",
            "accounts": ["aya-fitness"],
            "keywords": [],
            "options": {
                "since": "2026-12-01T00:00:00+08:00",
                "creators": {
                    "aya-fitness": {
                        "account": "aya_fitness",
                        "enrolled_at": "2026-12-11T04:42:03+00:00",
                        "lookback_hours": 24,
                    }
                },
                "checked_through": {},
            },
            "filters": {},
            "cursor_at": None,
        }
        (window, payload), = agent.make_plan([ig_cfg], self.now, "instagram", 60)
        self.assertEqual(window["kind"], "instagram")
        self.assertEqual(window["targets"], ["aya-fitness"])
        self.assertEqual(payload["account"], "aya_fitness")
        post = {
            "post_id": "Dg9tTEFEzUl",
            "source": "https://www.instagram.com/aya_fitness/p/Dg9tTEFEzUl/",
            "published": (self.now - timedelta(hours=2)).isoformat(),
            "caption": "Run",
            "photos": [{"url": "https://scontent.cdninstagram.com/1.jpg", "alt": "photo"}],
        }
        with patch.object(agent, "collect_instagram_local_with_meta", return_value=([post], 441796)):
            result = agent.collect(window, payload)
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["followers_count"], 441796)

    def test_daily_keyword_lookback_and_filters(self):
        self.cfg.update(scraper="twitter_twscrape", slug="daily", keywords=["language models"],
                        filters={"min_likes": 145}, options={"max_age_days": 2})
        plan = agent.make_plan([self.cfg], self.now, "daily", 10)
        self.assertEqual(len(plan), 2)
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
                reply(complete=True, items=[], failed=["al"]), reply(complete=False),
                reply(complete=False, manual=True)]):
            self.assertEqual(agent.collect(window, queries)["targets"], ["Bob"])
            self.assertIsNone(agent.collect(window, queries))
            with self.assertRaises(agent.ManualCheck):
                agent.collect(window, queries)

    def test_queue_retries_without_browser_or_provider(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with patch.object(agent, "rpc", return_value=[]):
            agent.run(db, {}, self.now, "feed", 1, dry_run=True)
        db.execute("insert into pending values ('a', '{}', ?)", (self.now.timestamp() + 200,))
        db.commit()
        with patch.object(agent, "rpc", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            agent.flush(db, {}, self.now)
        self.assertEqual(db.execute("select count(*) from pending").fetchone()[0], 1)
        with patch.object(agent, "rpc") as rpc:
            agent.flush(db, {}, self.now)
            agent.flush(db, {}, self.now)
            rpc.assert_called_once()


if __name__ == "__main__":
    unittest.main()
