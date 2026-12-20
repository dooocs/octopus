from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.instagram_local import (
    SHANGHAI,
    as_instagram_post,
    parse_post_page,
    parse_profile_entries,
    parse_profile_followers,
    select_instagram_windows,
)
from crawler.sources.x_local import CHINA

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
            "start_at": (END - timedelta(days=2)).isoformat(), "end_at": END.isoformat(),
            "items": [{"id": "123", "handle": "Sam", "text": "full text", "kind": "original",
                       "truncated": False, "at": (END - timedelta(minutes=3)).isoformat(), "like": 200}],
            **changes}


class LocalXTest(unittest.TestCase):
    def setUp(self):
        clock = patch("crawler.sources.twitter_feed._utcnow", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def collect(self, *windows, daily=False):
        return run_config(config(daily), DAY, state={"feed_cursor": CURSOR.isoformat()},
                          local_windows=tuple(windows))

    def test_feed_complete_reads_local_windows_without_external_api(self):
        result = self.collect(batch())
        self.assertEqual(result.state["last_window"]["requests"], 0)
        self.assertEqual(result.state["feed_cursor"], END.isoformat())
        self.assertEqual(result.rows[0]["content"], "full text")
        self.assertEqual(result.rows[0]["url"], "https://x.com/Sam/status/123")
        self.assertNotIn("items", result.state)
        self.assertEqual(self.collect(batch(items=[])).rows, [])

    def test_partial_local_feed_keeps_covered_accounts_and_records_missing(self):
        result = self.collect(batch(targets=["sam"]))
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.state["feed_cursor"], END.isoformat())
        self.assertEqual(result.state["feed_errors"], {"bob": "Missing local X window"})

    def test_local_thread_photo_and_video_poster_survive_normalization(self):
        window = batch()
        window["items"][0].update(
            kind="thread_reply", parent="111", root="101",
            photos=["https://pbs.twimg.com/media/demo.jpg"],
            videos=["https://pbs.twimg.com/amplify_video_thumb/1/img/poster.jpg"],
        )
        item = self.collect(window).rows[0]
        self.assertEqual(item["extra"]["kind"], "thread_reply")
        self.assertEqual(item["context_content"]["thread"]["conversation_id"], "101")
        self.assertEqual(item["context_content"]["thread"]["in_reply_to_id"], "111")
        self.assertNotIn("twimg.com", repr(item))

    def test_missing_stale_wrong_or_untrusted_data_is_not_a_hit(self):
        # With an already-consumed window and a fresh cursor (<11h), x_feed_accounts does a clean no-op.
        noop = self.collect(batch(end_at=CURSOR.isoformat()))
        self.assertEqual(noop.rows, [])
        self.assertTrue(noop.state.get("_noop"))
        self.assertEqual(noop.state["feed_cursor"], CURSOR.isoformat())

        # With an empty local window list and a stale cursor (>11h), it fails loudly.
        stale_cursor = (NOW - timedelta(hours=12)).isoformat()
        with self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
            run_config(config(False), DAY, state={"feed_cursor": stale_cursor}, local_windows=())

        # A stale window (>90 min old) must not be accepted even when newer than the cursor.
        stale_cursor = (NOW - timedelta(hours=12)).isoformat()
        with self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
            run_config(config(False), DAY, state={"feed_cursor": stale_cursor},
                       local_windows=(batch(end_at=(NOW - timedelta(minutes=95)).isoformat()),))

        for window in [batch(config_id="wrong"),
                       batch(start_at=CURSOR.isoformat()), batch(end_at=(NOW + timedelta(minutes=5)).isoformat()),
                       batch(kind="keyword"), batch(items=[{}]),
                       batch(targets=["unknown"])]:
            with self.subTest(window=window), self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
                self.collect(window)
        for changes in [{"truncated": True}, {"avatar": "https://example.com/bad"},
                        {"photos": ["http://example.com/image"]}, {"videos": ["https://example.com/v.jpg"]},
                        {"kind": "unknown"}]:
            w = batch()
            w["items"][0].update(changes)
            with self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
                self.collect(w)

    def test_daily_window_from_previous_morning_survives_cross_midnight_consumption(self):
        morning_end = NOW - timedelta(hours=19, minutes=20)
        tweet_time = morning_end - timedelta(hours=40)
        window = batch(
            "account",
            start_at=(morning_end - timedelta(days=2)).isoformat(),
            end_at=morning_end.isoformat(),
            items=[{"id": "555", "handle": "Sam", "text": "morning capture", "kind": "original",
                    "truncated": False, "at": tweet_time.isoformat(), "like": 200}],
        )
        result = run_config(config(True), DAY, state={}, local_windows=(window,))
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["extra"]["tweet_id"], "555")

    def test_all_daily_queries_covered_and_deduplicated(self):
        result = self.collect(batch("account"), batch("keyword", ["robot"]), daily=True)
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["extra"]["tweet_id"], "123")

    def test_daily_partial_coverage_still_returns_covered_items(self):
        result = self.collect(batch("account"), daily=True)
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["extra"]["tweet_id"], "123")


class LocalInstagramTest(unittest.TestCase):
    def test_select_instagram_windows_validates_and_filters_posts(self):
        now = datetime.now(SHANGHAI).replace(microsecond=0)
        end = now - timedelta(minutes=5)
        start = now - timedelta(days=5)
        since = now - timedelta(days=4)
        profiles = {"aya-fitness": {"key": "aya-fitness", "platform": "instagram", "account": "aya_fitness"}}
        good_item = {
            "post_id": "Dg9tTEFEzUl",
            "source": "https://www.instagram.com/aya_fitness/p/Dg9tTEFEzUl/",
            "published": (end - timedelta(hours=2)).isoformat(),
            "caption": "Morning workout",
            "photos": [{"url": "https://scontent-lax3-1.cdninstagram.com/v/photo.jpg", "alt": "run"}],
        }
        window = {
            "config_id": "fit-1",
            "kind": "instagram",
            "targets": ["aya-fitness"],
            "start_at": start.isoformat(),
            "end_at": end.isoformat(),
            "items": [good_item],
        }
        posts, covered = select_instagram_windows((window,), "fit-1", profiles, {"aya-fitness": since}, now)
        self.assertIn("aya-fitness", covered)
        self.assertEqual(len(posts["aya-fitness"]), 1)
        self.assertEqual(posts["aya-fitness"][0]["source"], good_item["source"])

        bad = {**window, "items": [{**good_item, "photos": [{"url": "https://evil.example/a.jpg", "alt": ""}]}]}
        posts_bad, covered_bad = select_instagram_windows((bad,), "fit-1", profiles, {"aya-fitness": since}, now)
        self.assertEqual((posts_bad, covered_bad), ({}, {}))

    def test_stdlib_profile_and_post_parser_match_instagram_json(self):
        import json
        media = {
            "code": "ABC123",
            "media_type": 8,
            "taken_at": 1797400000,
            "user": {"username": "aya_fitness"},
            "caption": {"text": "Hello gym"},
            "carousel_media": [
                {"media_type": 1, "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/1.jpg"}]}, "accessibility_caption": "one"},
                {"media_type": 1, "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/2.jpg"}]}, "accessibility_caption": "two"},
            ],
        }
        profile_html = (
            '<html><head><meta property="og:title" content="Aya (@aya_fitness)"></head>'
            f'<body><script type="application/json">{json.dumps({"m": media})}</script></body></html>'
        )
        entries = parse_profile_entries("aya_fitness", "https://www.instagram.com/aya_fitness/", profile_html)
        self.assertIn("ABC123", entries)

        post_html = (
            '<html><head><meta property="og:url" content="https://www.instagram.com/aya_fitness/p/ABC123/"></head>'
            f'<body><script type="application/json">{json.dumps({"m": media})}</script></body></html>'
        )
        post = parse_post_page("aya_fitness", "ABC123", post_html)
        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post["caption"], "Hello gym")
        self.assertEqual(len(post["photos"]), 2)
        validated = as_instagram_post(
            post,
            "aya_fitness",
            datetime.fromtimestamp(1797300000, timezone.utc),
            datetime.fromtimestamp(1797500000, timezone.utc),
        )
        self.assertEqual(validated["post_id"], "ABC123")

        mixed = {
            **media,
            "carousel_media": [
                media["carousel_media"][0],
                {"media_type": 2, "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/v.jpg"}]}},
                media["carousel_media"][1],
            ],
        }
        mixed_html = (
            '<html><head><meta property="og:url" content="https://www.instagram.com/aya_fitness/p/ABC123/"></head>'
            f'<body><script type="application/json">{json.dumps({"m": mixed})}</script></body></html>'
        )
        mixed_post = parse_post_page("aya_fitness", "ABC123", mixed_html)
        self.assertIsNotNone(mixed_post)
        assert mixed_post is not None
        self.assertEqual(
            [p["url"] for p in mixed_post["photos"]],
            ["https://scontent.cdninstagram.com/1.jpg", "https://scontent.cdninstagram.com/2.jpg"],
        )

        video_only = {**media, "media_type": 2}
        video_html = (
            '<html><head><meta property="og:url" content="https://www.instagram.com/aya_fitness/p/ABC123/"></head>'
            f'<body><script type="application/json">{json.dumps({"m": video_only})}</script></body></html>'
        )
        self.assertIsNone(parse_post_page("aya_fitness", "ABC123", video_html))

    def test_instagram_profile_followers_parser_supports_json_and_meta_fallback(self):
        import json
        json_html = (
            '<html><body><script type="application/json">'
            + json.dumps({"user": {"username": "aya_fitness", "follower_count": 441796}})
            + "</script></body></html>"
        )
        self.assertEqual(parse_profile_followers("aya_fitness", json_html), 441796)

        meta_html = (
            '<html><head><meta property="og:title" content="Aya (@aya_fitness)">'
            '<meta property="og:description" content="442K Followers, 397 Following, 4,146 Posts"></head></html>'
        )
        self.assertEqual(parse_profile_followers("aya_fitness", meta_html), 442000)

        meta_m = (
            '<html><head><meta property="og:description" content="1.2M Followers, 10 Following (@chloe_t)"></head></html>'
        )
        self.assertEqual(parse_profile_followers("chloe_t", meta_m), 1200000)


if __name__ == "__main__":
    unittest.main()
