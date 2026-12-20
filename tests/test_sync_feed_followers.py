from datetime import datetime, timedelta, timezone
import io
import json
import unittest
from unittest.mock import patch

from scripts.sync_feed_followers import (
    fetch_naver_followers,
    fetch_x_followers,
    is_stale,
    sync_followers,
)


class _JsonResponse:
    def __init__(self, payload):
        self._buf = io.BytesIO(json.dumps(payload).encode())

    def read(self, *args):
        return self._buf.read(*args)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeTable:
    def __init__(self, rows):
        self.rows = list(rows)
        self.updates = []

    def select(self, params):
        offset = int(params["offset"])
        limit = int(params["limit"])
        return self.rows[offset:offset + limit]

    def update(self, filters, fields):
        self.updates.append((filters, fields))


class SyncFeedFollowersTest(unittest.TestCase):
    def test_fetch_x_and_naver_followers_validate_payloads(self):
        with patch("scripts.sync_feed_followers.urlopen",
                   return_value=_JsonResponse({"user": {"screen_name": "Karpathy", "followers": 4549310}})):
            self.assertEqual(fetch_x_followers("karpathy"), 4549310)
        with patch("scripts.sync_feed_followers.urlopen",
                   return_value=_JsonResponse({"user": {"screen_name": "other", "followers": 100}})):
            self.assertIsNone(fetch_x_followers("karpathy"))
        with patch("scripts.sync_feed_followers.urlopen",
                   return_value=_JsonResponse({"result": {"subscriberCount": 4713}})):
            self.assertEqual(fetch_naver_followers("knydiary"), 4713)

    def test_sync_skips_fresh_and_hidden_and_survives_individual_errors(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(is_stale(None, now, 7))
        self.assertFalse(is_stale((now - timedelta(days=2)).isoformat(), now, 7))
        self.assertTrue(is_stale((now - timedelta(days=8)).isoformat(), now, 7))

        table = _FakeTable([
            {"creator_key": "x-karpathy", "platform": "x", "account": "karpathy", "enabled": True, "visible": True,
             "followers_count": None, "followers_updated_at": None},
            {"creator_key": "x-fresh", "platform": "x", "account": "fresh", "enabled": True, "visible": True,
             "followers_count": 500, "followers_updated_at": (now - timedelta(days=1)).isoformat()},
            {"creator_key": "x-hidden", "platform": "x", "account": "hidden", "enabled": False, "visible": False,
             "followers_count": None, "followers_updated_at": None},
            {"creator_key": "x-broken", "platform": "x", "account": "broken", "enabled": True, "visible": True,
             "followers_count": None, "followers_updated_at": None},
            {"creator_key": "kim-nayoung-runner", "platform": "naver", "account": "knydiary", "enabled": True, "visible": True,
             "followers_count": 4000, "followers_updated_at": (now - timedelta(days=10)).isoformat()},
        ])

        def fake_x(account):
            if account == "broken":
                raise ValueError("temporary")
            return 4549310

        stats = sync_followers(
            table,
            platforms=("x", "naver"),
            stale_days=7,
            pause_seconds=0,
            now=now,
            fetchers={"x": fake_x, "naver": lambda acc: 4713},
        )
        self.assertEqual(stats, {"updated": 2, "failed": 1, "skipped_fresh": 1})
        self.assertEqual(
            [(f["creator_key"], u["followers_count"]) for f, u in table.updates],
            [("eq.x-karpathy", 4549310), ("eq.kim-nayoung-runner", 4713)],
        )


if __name__ == "__main__":
    unittest.main()
