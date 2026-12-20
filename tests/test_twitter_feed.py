from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.twitter_feed import (
    KIND_ORIGINAL,
    KIND_QUOTE,
    KIND_REPLY,
    KIND_RETWEET,
    KIND_THREAD,
    classify,
    clean_text,
    fetch_window,
    strip_x_sources,
)
from crawler.sources.x_local import CHINA, media_of

NOW = datetime(2026, 10, 16, 2, 0, tzinfo=timezone.utc)  # 10:00 Beijing time
END = NOW - timedelta(minutes=5)
DAY = END.astimezone(CHINA).date().isoformat()


def _tweet(tweet_id: str, user: str, user_id: str, text: str = "hello", **extra) -> dict:
    return {
        "type": "tweet",
        "id": tweet_id,
        "url": f"https://x.com/{user}/status/{tweet_id}",
        "text": text,
        "createdAt": "Thu Oct 16 01:30:00 +0000 2026",
        "likeCount": 5,
        "retweetCount": 1,
        "replyCount": 0,
        "quoteCount": 0,
        "viewCount": 100,
        "lang": "en",
        "isReply": False,
        "conversationId": tweet_id,
        "author": {"userName": user, "id": user_id, "name": user.title(), "profilePicture": f"https://pbs.twimg.com/{user}_normal.jpg"},
        **extra,
    }


def _config(accounts=("karpathy", "sama"), enrich=None) -> dict:
    return {
        "id": "00000000-0000-0000-0000-000000000001",
        "name": "动态 · X 博主",
        "scraper": "twitter_feed",
        "enabled": True,
        "priority": 100,
        "source_type": "social",
        "sub_source_type": "x_feed_accounts",
        "item_type": "post",
        "input_schema_version": 1,
        "input": {
            "source": {"watch_accounts": list(accounts)},
            "fetch": {"max_lookback_hours": 24, "overlap_minutes": 5, "max_pages": 5},
            "filters": {},
            "enrich": enrich if enrich is not None else [],
        },
    }


def _local_window(items: list[dict], targets=("karpathy", "sama"), start=None, end=None) -> dict:
    return {
        "config_id": "00000000-0000-0000-0000-000000000001",
        "kind": "feed",
        "targets": list(targets),
        "start_at": (start or (NOW - timedelta(hours=24, minutes=5))).isoformat(),
        "end_at": (end or END).isoformat(),
        "items": items,
    }


class WindowTest(unittest.TestCase):
    def test_first_run_looks_back_the_whole_lookback(self) -> None:
        self.assertEqual(fetch_window({}, NOW, max_lookback_hours=24, overlap_minutes=5), (NOW - timedelta(hours=24), NOW))

    def test_next_run_starts_at_the_cursor_minus_the_overlap(self) -> None:
        state = {"feed_cursor": (NOW - timedelta(hours=1)).isoformat()}
        self.assertEqual(fetch_window(state, NOW, max_lookback_hours=24, overlap_minutes=5)[0], NOW - timedelta(minutes=65))

    def test_six_oclock_run_covers_the_night_from_the_one_oclock_cursor(self) -> None:
        six = datetime(2026, 10, 15, 22, 0, tzinfo=timezone.utc)  # 06:00 Beijing
        one = datetime(2026, 10, 15, 17, 0, tzinfo=timezone.utc)  # 01:00 Beijing
        since, until = fetch_window({"feed_cursor": one.isoformat()}, six, max_lookback_hours=24, overlap_minutes=5)
        self.assertEqual((since, until), (one - timedelta(minutes=5), six))

    def test_an_old_cursor_is_clamped_to_the_lookback(self) -> None:
        state = {"feed_cursor": "2026-10-01T00:00:00+00:00"}
        self.assertEqual(fetch_window(state, NOW, max_lookback_hours=24, overlap_minutes=5)[0], NOW - timedelta(hours=24))


class ClassifyTest(unittest.TestCase):
    def test_kinds(self) -> None:
        self.assertEqual(classify(_tweet("1", "a", "10")), KIND_ORIGINAL)
        self.assertEqual(classify(_tweet("2", "a", "10", retweeted_tweet={"id": "9"})), KIND_RETWEET)
        self.assertEqual(classify(_tweet("3", "a", "10", text="RT @b: hi")), KIND_RETWEET)
        self.assertEqual(classify(_tweet("4", "a", "10", quoted_tweet={"id": "9"})), KIND_QUOTE)
        self.assertEqual(classify(_tweet("41", "a", "10", isQuote=True)), KIND_QUOTE)
        self.assertEqual(classify(_tweet("42", "a", "10", is_quote_status=True)), KIND_QUOTE)
        self.assertEqual(classify(_tweet("43", "a", "10", quoted_status_id="9")), KIND_QUOTE)
        self.assertEqual(classify(_tweet("44", "a", "10", retweetedTweet={"id": "9"})), KIND_RETWEET)
        linked = _tweet("45", "a", "10", text="Forward this https://t.co/q",
                        entities={"urls": [{"url": "https://t.co/q", "expanded_url": "https://x.com/someone/status/999", "display_url": "x.com/someone/…"}]})
        self.assertEqual(classify(linked), KIND_QUOTE)
        own = _tweet("46", "a", "10", entities={"urls": [{"url": "https://t.co/o", "expanded_url": "https://twitter.com/a/status/46/photo/1"}]})
        self.assertEqual(classify(own), KIND_ORIGINAL, "a link to the post itself is not a quote")
        site = _tweet("47", "a", "10", entities={"urls": [{"url": "https://t.co/s", "expanded_url": "https://simonwillison.net/2026/Oct/21/x/"}]})
        self.assertEqual(classify(site), KIND_ORIGINAL)
        self.assertEqual(classify(_tweet("48", "a", "10", isQuote=False, quoted_tweet=None)), KIND_ORIGINAL)
        self.assertEqual(classify(_tweet("5", "a", "10", isReply=True, inReplyToId="9", inReplyToUserId="20")), KIND_REPLY)
        self.assertEqual(classify(_tweet("6", "a", "10", isReply=True, inReplyToId="1", inReplyToUserId="10", conversationId="1")), KIND_THREAD)

    def test_media_is_read_from_extended_entities(self) -> None:
        raw = _tweet("1", "a", "10", extendedEntities={"media": [
            {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/x.jpg", "original_info": {"width": 800, "height": 600}},
            {"type": "video", "media_url_https": "https://pbs.twimg.com/cover.jpg"},
        ]})
        self.assertEqual([(m.type, m.url, m.width) for m in media_of(raw)], [
            ("photo", "https://pbs.twimg.com/media/x.jpg", 800),
            ("video", "https://pbs.twimg.com/cover.jpg", None),
        ])


class CleanTextTest(unittest.TestCase):
    def test_own_media_link_is_removed_and_links_are_expanded(self) -> None:
        raw = {
            "text": "Gemini 4 Argon sets a new record.\n\nDetails: https://t.co/aaa https://t.co/med",
            "entities": {"urls": [{"url": "https://t.co/aaa", "expanded_url": "https://blog.example.com/argon", "display_url": "blog.example.com/argon"}]},
            "extendedEntities": {"media": [{"url": "https://t.co/med", "type": "photo", "media_url_https": "https://pbs.twimg.com/media/x.jpg"}]},
        }
        text, links = clean_text(raw)
        self.assertEqual(text, "Gemini 4 Argon sets a new record.\n\nDetails: https://blog.example.com/argon")
        self.assertEqual(links, [{"url": "https://blog.example.com/argon", "display_url": "blog.example.com/argon"}])

    def test_media_only_post_has_empty_text_and_unknown_tco_is_kept(self) -> None:
        self.assertEqual(clean_text({"text": "https://t.co/med", "extendedEntities": {"media": [{"url": "https://t.co/med"}]}}), ("", []))
        self.assertEqual(clean_text({"text": "see https://t.co/zzz"})[0], "see https://t.co/zzz")


class FeedRunTest(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch("crawler.sources.twitter_feed._utcnow", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def _run(self, windows: tuple[dict, ...], state=None, config=None):
        return run_config(config or _config(), DAY, state=state or {}, local_windows=windows)

    def test_keeps_originals_and_own_threads_from_local_windows(self) -> None:
        items = [
            {"id": "100", "handle": "karpathy", "name": "Karpathy", "text": "new model notes",
             "kind": "original", "truncated": False, "at": (NOW - timedelta(minutes=30)).isoformat(),
             "photos": ["https://pbs.twimg.com/media/a.jpg"],
             "avatar": "https://pbs.twimg.com/profile_images/karpathy_normal.jpg"},
            {"id": "101", "handle": "karpathy", "name": "Karpathy", "text": "2/ more",
             "kind": "thread_reply", "parent": "100", "root": "100",
             "truncated": False, "at": (NOW - timedelta(minutes=25)).isoformat()},
            {"id": "103", "handle": "sama", "name": "Sama", "text": "look at this",
             "kind": "quote", "truncated": False, "at": (NOW - timedelta(minutes=20)).isoformat()},
            {"id": "105", "handle": "Sama", "name": "Sama", "text": "shipping today",
             "kind": "original", "truncated": False, "at": (NOW - timedelta(minutes=15)).isoformat()},
        ]
        result = self._run((_local_window(items),), state={"feed_cursor": (NOW - timedelta(hours=1)).isoformat()})

        ids = sorted(row["extra"]["tweet_id"] for row in result.rows)
        self.assertEqual(ids, ["100", "101", "105"])
        thread = next(r for r in result.rows if r["extra"]["tweet_id"] == "101")
        self.assertEqual(thread["context_content"]["thread"], {"conversation_id": "100", "is_root": False, "in_reply_to_id": "100"})
        root = next(r for r in result.rows if r["extra"]["tweet_id"] == "100")
        self.assertTrue(root["context_content"]["thread"]["is_root"])
        self.assertEqual(root["context_content"]["media"], [])
        self.assertNotIn("avatar_source_url", root["extra"])
        self.assertEqual(root["url"], "https://x.com/karpathy/status/100")
        self.assertEqual(result.state["feed_cursor"], END.isoformat())
        self.assertNotIn("feed_errors", result.state)

    def test_media_archive_replaces_sources_with_oss_urls_and_skips_failures(self) -> None:
        items = [
            {"id": "200", "handle": "karpathy", "name": "Karpathy", "text": "pics and video",
             "kind": "original", "truncated": False, "at": (NOW - timedelta(minutes=20)).isoformat(),
             "photos": ["https://pbs.twimg.com/media/ok.jpg", "https://pbs.twimg.com/media/broken.jpg"],
             "videos": ["https://pbs.twimg.com/amplify_video_thumb/1/img/cover.jpg"],
             "avatar": "https://pbs.twimg.com/profile_images/karpathy_bigger.jpg"},
        ]

        def fake_archive(url: str, prefix: str):
            if "broken" in url:
                return None
            return {"url": f"https://www.amazingindex.com/{prefix}/{url.rsplit('/', 1)[1]}", "key": f"{prefix}/x"}

        with patch("crawler.sources.twitter_feed.archive_media", side_effect=fake_archive) as archive:
            result = self._run((_local_window(items),), config=_config(enrich=[{"name": "media_archive"}]))
        row = result.rows[0]
        self.assertEqual(
            [(m["type"], m["url"]) for m in row["context_content"]["media"]],
            [
                ("photo", "https://www.amazingindex.com/media/x/ok.jpg"),
                ("video", "https://www.amazingindex.com/media/x/cover.jpg"),
            ],
        )
        self.assertNotIn("twimg", repr(row))
        self.assertEqual(row["extra"]["avatar_url"], "https://www.amazingindex.com/media/x/avatars/karpathy_400x400.jpg")
        self.assertIn(("https://pbs.twimg.com/profile_images/karpathy_400x400.jpg", "media/x/avatars"), [c.args for c in archive.call_args_list])

    def test_missing_local_windows_fails_without_advancing_cursor(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
            self._run(())

    def test_an_empty_local_window_is_a_success_and_moves_the_cursor(self) -> None:
        result = self._run((_local_window([]),))
        self.assertEqual(result.rows, [])
        self.assertEqual(result.state["feed_cursor"], END.isoformat())


class DailyTwitterAdapterTest(unittest.TestCase):
    def test_missing_local_windows_fails(self) -> None:
        config = {
            "id": "cfg-1", "name": "X AI Leaders", "scraper": "twitter_twscrape", "enabled": True, "priority": 100,
            "source_type": "social", "sub_source_type": "x_ai_leaders", "item_type": "post", "input_schema_version": 1,
            "input": {"source": {"watch_accounts": ["karpathy"], "tracked_keywords": []}, "fetch": {"max_age_days": 2},
                      "filters": {"timeline_min_faves": 0}, "enrich": []},
        }
        with self.assertRaisesRegex(RuntimeError, "No fresh local X windows"):
            run_config(config, "2026-10-16", local_windows=())


class StripSourcesTest(unittest.TestCase):
    def test_strip_x_sources_drops_cdn_urls_and_unarchived_media(self) -> None:
        context = {"media": [
            {"type": "photo", "source_url": "https://pbs.twimg.com/a.jpg", "url": "https://www.amazingindex.com/media/x/a.jpg", "key": "media/x/a.jpg", "width": 1, "height": 2},
            {"type": "photo", "source_url": "https://pbs.twimg.com/b.jpg", "width": None, "height": None},
        ], "thread": {"conversation_id": "1"}}
        extra = {"avatar_source_url": "https://pbs.twimg.com/x_400x400.jpg", "avatar_url": "https://www.amazingindex.com/media/x/avatars/x.jpg"}
        self.assertTrue(strip_x_sources(context, extra))
        self.assertEqual(context["media"], [{"type": "photo", "url": "https://www.amazingindex.com/media/x/a.jpg", "key": "media/x/a.jpg", "width": 1, "height": 2}])
        self.assertEqual(extra, {"avatar_url": "https://www.amazingindex.com/media/x/avatars/x.jpg"})
        self.assertFalse(strip_x_sources(context, extra), "a clean row is unchanged")


if __name__ == "__main__":
    unittest.main()
