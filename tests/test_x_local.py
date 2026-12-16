from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.twitter import TwitterAdapter
from crawler.sources.twitter_feed import TwitterFeedAdapter
from crawler.sources.twitterapi_io import TwitterApiError
from crawler.sources.x_local import CHINA

import httpx

NOW = datetime.now(timezone.utc).replace(microsecond=0)
END = NOW - timedelta(minutes=6)
DAY = END.astimezone(CHINA).date().isoformat()
CURSOR = NOW - timedelta(hours=1)


def config(daily=False):
    return {
        "id": "one", "scraper": "twitter_twscrape" if daily else "twitter_feed",
        "name": "test", "source_type": "social", "item_type": "post",
        "sub_source_type": "x_twitter" if daily else "x_feed_accounts",
        "input": {"source": {"watch_accounts": ["sam", "Bob"],
                             **({"tracked_keywords": ["robot"]} if daily else {})},
                  "filters": {}, "fetch": {}, "enrich": []},
    }


def batch(kind="feed", targets=None, **changes):
    return {"config_id": "one", "kind": kind, "targets": targets or ["sam", "Bob"],
            "start_at": (END-timedelta(days=2)).isoformat(), "end_at": END.isoformat(),
            "items": [{"id": "123", "handle": "Sam", "text": "full text", "kind": "original",
                       "truncated": False, "at": (END-timedelta(minutes=3)).isoformat(), "like": 200}],
            **changes}


class LocalXTest(unittest.TestCase):
    def setUp(self):
        clock = patch("crawler.sources.twitter_feed._utcnow", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        env = patch.dict(os.environ, {"TWITTERAPI_IO_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def collect(self, *windows, daily=False):
        return run_config(config(daily), DAY, state={"feed_cursor": CURSOR.isoformat()},
                          local_windows=tuple(windows))

    def test_feed_complete_does_not_even_require_provider_key(self):
        result = self.collect(batch())
        self.assertEqual(result.state["last_window"]["requests"], 0)
        self.assertEqual(result.state["feed_cursor"], END.isoformat())
        self.assertEqual(result.rows[0]["content"], "full text")
        self.assertEqual(result.rows[0]["url"], "https://x.com/Sam/status/123")
        self.assertNotIn("items", result.state)
        self.assertEqual(self.collect(batch(items=[])).rows, [])

    def test_only_missing_accounts_are_billed(self):
        queries = []
        def transport(req):
            queries.append(req.url.params["query"])
            return httpx.Response(200, json={"tweets": [], "has_next_page": False})
        with patch.dict(os.environ, {"TWITTERAPI_IO_KEY": "mock"}), patch.object(
                TwitterFeedAdapter, "transport", httpx.MockTransport(transport)):
            result = self.collect(batch(targets=["sam"]))
        self.assertEqual(len(queries), 1)
        self.assertIn("(from:bob)", queries[0])
        self.assertNotIn("sam", queries[0])
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.state["feed_cursor"], END.isoformat())

    def test_local_thread_and_photo_survive_existing_normalization(self):
        window = batch()
        window["items"][0].update(kind="thread_reply", parent="111", root="101",
                                  photos=["https://pbs.twimg.com/media/demo.jpg"])
        item = self.collect(window).rows[0]
        self.assertEqual(item["extra"]["kind"], "thread_reply")
        self.assertEqual(item["context_content"]["thread"]["conversation_id"], "101")
        self.assertEqual(item["context_content"]["thread"]["in_reply_to_id"], "111")
        self.assertNotIn("twimg.com", repr(item))

    def test_api_page_truncation_cannot_advance_watermark(self):
        def transport(req):
            return httpx.Response(200, json={"tweets": [], "has_next_page": True})
        with patch.dict(os.environ, {"TWITTERAPI_IO_KEY": "mock"}), patch.object(
                TwitterFeedAdapter, "transport", httpx.MockTransport(transport)):
            with self.assertRaisesRegex(RuntimeError, "continuation"):
                self.collect(batch(targets=["sam"]))

    def test_missing_stale_wrong_or_untrusted_data_is_not_a_hit(self):
        for window in [batch(config_id="wrong"), batch(end_at=CURSOR.isoformat()),
                       batch(start_at=CURSOR.isoformat()), batch(end_at=(NOW+timedelta(minutes=1)).isoformat()),
                       batch(kind="keyword"), batch(items=[{}]), batch(targets=["bob"]),
                       batch(targets=["unknown"]), batch(end_at=(NOW-timedelta(minutes=27)).isoformat())]:
            with self.subTest(window=window), self.assertRaises(TwitterApiError):
                self.collect(window)
        for changes in [{"truncated": True}, {"avatar": "https://example.com/bad"},
                        {"photos": ["http://example.com/image"]}, {"kind":"unknown"}]:
            w = batch()
            w["items"][0].update(changes)
            with self.assertRaises(TwitterApiError):
                self.collect(w)

    def test_all_daily_queries_covered_and_deduplicated(self):
        result = self.collect(batch("account"), batch("keyword", ["robot"]), daily=True)
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["extra"]["tweet_id"], "123")

    def test_uncovered_keyword_still_searched(self):
        with patch.dict(os.environ, {"TWITTERAPI_IO_KEY":"mock"}), patch.object(
                TwitterAdapter, "_paginated_fetch", return_value=[]) as fetch:
            self.collect(batch("account"), daily=True)
        fetch.assert_awaited_once()
        self.assertIn("robot", fetch.await_args.args[1]["query"])
