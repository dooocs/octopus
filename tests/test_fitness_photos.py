import hashlib
import io
import json
import unittest
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from lxml import etree, html
from PIL import Image

from crawler.core.contracts import RunContext, ScraperConfig
from crawler.sources.fitness_photos import (
    CREATORS, SUBSCRIPTIONS, FitnessPhotos, collect_creator, failure_summary, page, parse_instagram, parse_sina, published,
)
from scripts.collect_fitness import configuration, enroll_subscriptions, main, projection, raw_snapshot, store_photo


class FitnessPhotosTest(unittest.TestCase):
    def test_sina_reads_author_paragraphs_and_original_gallery_in_order(self):
        person = {"account": "me"}
        doc = html.fromstring('''<div><div class="user-info"><b class="username">me</b><i class="pub-time">26-12-10 08:00</i></div>
          <article class="article-content"><p>第一行  <a>#标签</a><br><br>第二行<img alt="[笑]"></p>
          <div class="image-grid"><img src="http://wx1.sinaimg.cn/middle/a.jpg"><img src="https://wx2.sinaimg.cn/middle/b.jpg"></div>
          <div>无关的推荐和评论</div></article></div>''')
        post = parse_sina(person, "1", doc)
        self.assertEqual(post["caption"], "第一行  #标签\n\n第二行[笑]")
        self.assertEqual([p["url"] for p in post["photos"]], ["https://wx1.sinaimg.cn/middle/a.jpg", "https://wx2.sinaimg.cn/middle/b.jpg"])
        self.assertIsNone(parse_sina({"account": "another"}, "1", doc))

    def test_instagram_reads_full_owner_caption_and_all_children(self):
        text = '  Good day!  🌞\n\n' + "x" * 400 + '\n#workout @author'
        person = {"account": "athlete"}
        pics = [{"media_type": 1, "image_versions2": {"candidates": [{"url": f"https://test.cdninstagram.com/{i}.jpg"}]}} for i in range(3)]
        media = {"code": "code", "user": {"username": "athlete"}, "media_type": 8, "taken_at": 1795859454,
                 "caption": {"text": text}, "carousel_media": pics}
        doc = html.fromstring('<html><head><meta property="og:url" content="https://www.instagram.com/athlete/p/code/">'
                              '<meta property="og:description" content="truncated copy…"></head><body>'
                              '<script type="application/json">' + json.dumps({"media": media}) + '</script></body></html>')
        post = parse_instagram(person, "code", doc)
        self.assertEqual(post["caption"], text)
        self.assertEqual(len(post["photos"]), 3)
        self.assertEqual(post["photos"][2]["url"], "https://test.cdninstagram.com/2.jpg")
        self.assertIsNone(parse_instagram({"account": "other"}, "code", doc))

    def test_instagram_diagnostics_distinguish_profile_and_post_without_exposing_urls(self):
        response = requests.Response()
        response.status_code = 429
        response.url = "https://www.instagram.com/runner/?private=value"
        error = requests.HTTPError("private", response=response)
        self.assertEqual(failure_summary(error), "HTTP 429, Instagram profile, redirects=0, Retry-After=absent")
        original = requests.Response()
        original.url = "https://www.instagram.com/p/abc/?private=value"
        response.history = [original]
        response.headers["Retry-After"] = "300"
        self.assertEqual(failure_summary(error), "HTTP 429, Instagram post, redirects=1, Retry-After=300s")
        self.assertEqual(failure_summary(ValueError("private")), "ValueError")
        doc = html.fromstring("<html><body>no posts</body></html>")
        with patch("crawler.sources.fitness_photos.page", return_value=doc), self.assertRaises(ValueError) as caught:
            collect_creator(CREATORS["na-rin"], published("2026-12-15"), published("2026-12-16"))
        self.assertIn("Instagram profile", failure_summary(caught.exception))
        with self.assertRaises(ValueError) as caught:
            parse_instagram(CREATORS["na-rin"], "abc", doc)
        self.assertIn("Instagram post", failure_summary(caught.exception))

    def test_naver_reads_the_enrolled_authors_recent_title_and_own_feed_cover(self):
        person = CREATORS["kim-nayoung-runner"]
        url = person["profile"] + "/123"
        cover = "https://blogthumb.pstatic.net/cover.jpg"
        def item(link, title, date="Thu, 10 Dec 2026 19:00:00 +0900"):
            return (f"<item><link>{link}</link><title>{title}</title><pubDate>{date}</pubDate>"
                    f'<description><![CDATA[<p>body</p><img src="https://other.test/banner.jpg">'
                    f'<img src="{cover}">]]></description></item>')
        entries = [
            item(url + "?fromRss=true", "Run &amp; race"),
            item(person["profile"] + "/124", "Old", "Wed, 09 Dec 2026 19:00:00 +0900"),
            item("https://blog.naver.com/other/125", "Wrong owner"),
            item(person["profile"] + "/126", "광고: Sale"),
        ]
        doc = etree.fromstring((f'<rss><channel><link>{person["profile"]}</link>'
                                + "".join(entries) + "</channel></rss>").encode())
        since, until = published("2026-12-10T12:00+08:00"), published("2026-12-11T12:00+08:00")
        with patch("crawler.sources.fitness_photos.page", return_value=doc) as fetch:
            row, = collect_creator(person, since, until)
            fetch.assert_called_once_with("https://rss.blog.naver.com/knydiary.xml", rss=True)
            self.assertEqual((row.url, row.content, row.source_published_date.isoformat()),
                             (url, "Run & race", "2026-12-10T18:00:00+08:00"))
            self.assertEqual((row.context_content["body_format"], row.extra["photos"]), ("author_title", [{"url": cover}]))
            doc.find("channel/link").text = "https://blog.naver.com/other"
            with self.assertRaisesRegex(ValueError, "RSS channel"):
                collect_creator(person, since, until)

    def test_ameba_requires_the_matching_article_and_its_own_cover(self):
        person = {"key": "runner", "account": "runner", "platform": "ameba", "profile": "https://ameblo.jp/runner/",
                  "name": "Runner", "tag": "跑步"}
        url = person["profile"] + "entry-123.html"
        cover = "https://stat.ameba.jp/user_images/20261210/23/runner/a/b/image.jpg"
        doc = etree.fromstring(f'<rss><channel><link>{person["profile"]}</link>'
                               f'<item><title>原題</title><link>{url}</link>'
                               '<pubDate>Thu, 10 Dec 2026 23:59:16 +0900</pubDate></item></channel></rss>'.encode())
        def article(link, image):
            return html.fromstring(f'<html><head><meta property="og:url" content="{link}">'
                                   f'<meta property="og:image" content="{image}"></head></html>')
        since, until = published("2026-12-10T12:00+08:00"), published("2026-12-11T12:00+08:00")
        with patch("crawler.sources.fitness_photos.page", side_effect=[doc, article(url, cover)]):
            row, = collect_creator(person, since, until)
            self.assertEqual((row.url, row.content, row.context_content["published"]),
                             (url, "原題", "2026-12-10T22:59:16+08:00"))
            self.assertEqual(row.extra["photos"], [{"url": cover}])
        with patch("crawler.sources.fitness_photos.page", side_effect=[doc, article(url, cover.replace("runner", "other"))]):
            self.assertEqual(collect_creator(person, since, until), [])
        with patch("crawler.sources.fitness_photos.page", side_effect=[doc, article(url + "?wrong", cover)]):
            with self.assertRaisesRegex(ValueError, "permalink"):
                collect_creator(person, since, until)

    def test_all_nine_existing_posts_are_complete_without_publishing_archive_fillers(self):
        config = configuration("2026-12-09T23:45:00+08:00")
        originals = [p for p in CREATORS.values() if "source" in p]
        self.assertEqual(len(originals), 9)
        self.assertEqual(sum(len(p["photos"]) for p in originals), 62)
        for person in originals:
            row = raw_snapshot(config, person, person, "2026-12-10")
            media = [{"type": "photo", "url": p["sha256"], "width": p["width"], "height": p["height"]} for p in person["photos"]]
            post = projection(row, media)
            self.assertEqual(post["text_original"], person["caption"])
            self.assertEqual(post["text_zh"], "")
            self.assertEqual(post["published_at"], row["source_published_date"])
            self.assertEqual(post["media"][0]["body_format"], "author_original")
            since = published("2026-12-10T00:00+08:00")
            with patch("crawler.sources.fitness_photos.listing", return_value=[("archive", "2025-09-18 08:00")]), patch(
                    "crawler.sources.fitness_photos.source_photo") as fetch:
                self.assertEqual(collect_creator(person, since, since + timedelta(hours=8)), [])
                fetch.assert_not_called()

    def test_enrollment_is_atomic_and_respects_later_admin_removals(self):
        row = {**configuration("2026-12-01T00:00+08:00"), "id": "fitness", "updated_date": "revision"}
        row["input"]["source"] = {"creators": ["chen-nuanyang"]}
        previous = row["input"]["fetch"]["since"]
        now = published("2026-12-10T10:03+08:00")
        configs = MagicMock()
        result = enroll_subscriptions(configs, row, now)
        settings = result["input"]
        self.assertEqual(settings["source"]["creators"], ["chen-nuanyang", *SUBSCRIPTIONS])
        self.assertEqual(settings["fetch"], {"since": previous, "enrolled_at": dict.fromkeys(SUBSCRIPTIONS, now.isoformat())})
        configs.update.assert_called_once_with({"id": "eq.fitness", "updated_date": "eq.revision"}, {"input": settings}, require_match=True)
        settings["source"]["creators"].remove("tanshui-wu")
        self.assertIs(enroll_subscriptions(configs, result, now + timedelta(days=1)), result)
        self.assertEqual(configs.update.call_count, 1)

    def test_new_instagram_subscriptions_enroll_once_with_one_day_of_history(self):
        now = published("2026-12-16T17:00+08:00")
        expected = {"na-rin": ("Na Rin", "rrin___175"), "yuri-nakajima": ("中嶋友里", "yuri1229")}
        for key, (name, account) in expected.items():
            person = SUBSCRIPTIONS[key]
            self.assertEqual((person["name"], person["account"], person["platform"]), (name, account, "instagram"))
            self.assertEqual(person["profile"], f"https://www.instagram.com/{account}/")
            self.assertEqual(person["initial_lookback_hours"], 24)
        row = {**configuration("2026-12-01T00:00+08:00"), "id": "fitness", "updated_date": "revision"}
        row["input"]["source"] = {"creators": ["chen-nuanyang"]}
        row["input"]["fetch"]["enrolled_at"] = dict.fromkeys(SUBSCRIPTIONS.keys() - expected.keys(), now.isoformat())
        configs = MagicMock()
        updated = enroll_subscriptions(configs, row, now)
        self.assertCountEqual(updated["input"]["source"]["creators"], ["chen-nuanyang", *expected])
        self.assertIs(enroll_subscriptions(configs, updated, now), updated)
        configs.update.assert_called_once()

    def test_retired_creator_is_skipped_then_removed_once_from_existing_subscriptions(self):
        now = published("2026-12-10T10:03+08:00")
        row = {**configuration(now.isoformat()), "id": "fitness", "updated_date": "revision"}
        self.assertNotIn("yuri-yasui", row["input"]["source"]["creators"])
        row["input"]["source"] = {"creators": ["chen-nuanyang", "yuri-yasui", "tomo-okabe"]}
        row["input"]["fetch"]["enrolled_at"] = dict.fromkeys([*SUBSCRIPTIONS, "yuri-yasui"], now.isoformat())
        with patch("crawler.sources.fitness_photos.collect_creator", return_value=[]) as collect:
            FitnessPhotos().discover(RunContext("2026-12-10"), ScraperConfig.from_mapping(row))
            self.assertCountEqual([c.args[0]["key"] for c in collect.call_args_list], ["chen-nuanyang", "tomo-okabe"])
        configs = MagicMock()
        result = enroll_subscriptions(configs, row, now)
        self.assertEqual(result["input"]["source"]["creators"], ["chen-nuanyang", "tomo-okabe"])
        self.assertEqual(result["input"]["fetch"], row["input"]["fetch"])
        self.assertIs(enroll_subscriptions(configs, result, now), result)
        configs.update.assert_called_once_with({"id": "eq.fitness", "updated_date": "eq.revision"},
                                               {"input": result["input"]}, require_match=True)

    def test_daily_window_respects_enrollment_and_individual_checkpoints(self):
        settings = configuration("2025-01-01T00:00+08:00")
        keys = ["chen-nuanyang", "tanshui-wu", "shiying-vivi", "tomo-okabe", "shim-euddeum"]
        settings["input"]["source"] = {"creators": keys}
        enrolled = "2026-12-01T12:35:03+08:00"
        advanced = "2026-12-02T08:20:00+08:00"
        settings["input"]["fetch"]["enrolled_at"] = dict.fromkeys(keys[1:], enrolled)
        ctx = RunContext("2026-12-04", state={"checked_through": {"shiying-vivi": advanced, "shim-euddeum": advanced}})
        with patch("crawler.sources.fitness_photos.collect_creator", return_value=[]) as collect:
            self.assertEqual(FitnessPhotos().discover(ctx, ScraperConfig.from_mapping(settings)), [])
        self.assertEqual({c.args[0]["key"]: c.args[1] for c in collect.call_args_list},
                         dict(zip(keys, [published(settings["input"]["fetch"]["since"]), published(enrolled),
                                         published(advanced), published(enrolled) - timedelta(hours=24), published(advanced)])))

    def test_bootstrap_does_not_create_cards_for_subscription_only_profiles(self):
        row = {**configuration("2026-12-01T00:00+08:00"), "id": "fitness", "updated_date": "revision"}
        row["input"]["source"] = {"creators": list(SUBSCRIPTIONS)}
        configs, posts = MagicMock(), MagicMock()
        configs.select.return_value = [row]
        posts.select.return_value = []
        with patch("sys.argv", ["collect_fitness", "--bootstrap"]), patch("scripts.collect_fitness.SupabaseRestClient.from_env"), \
                patch("scripts.collect_fitness.SupabaseTable", side_effect=[configs, posts]), \
                patch("scripts.collect_fitness._get_bucket"), patch("scripts.collect_fitness.archive_row") as archive:
            main()
        archive.assert_not_called()
        posts.upsert.assert_not_called()

    def test_separate_new_posts_from_same_creator_are_kept(self):
        person = CREATORS["chen-nuanyang"]
        entries = [("01", "2026-12-10 08:00"), ("02", "2026-12-10 08:01")]
        def original(_person, key):
            return {**person, "source": "https://www.sina.cn/news/detail/" + key + ".html",
                    "caption": "☀️", "published": "2026-12-10T08:01+08:00"}
        with patch("crawler.sources.fitness_photos.listing", return_value=entries), patch("crawler.sources.fitness_photos.source_photo", original):
            rows = collect_creator(person, published("2026-12-09"), published("2026-12-11"))
        self.assertEqual(len({r.url for r in rows}), 2)

    def test_archives_exact_source_bytes(self):
        buf = io.BytesIO()
        Image.new("RGB", (145, 225), "#284748").save(buf, "JPEG", quality=94, comment=b"unchanged")
        data = buf.getvalue()
        bucket = MagicMock()
        bucket.object_exists.return_value = False
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.iter_content.return_value = [data]
        with patch("scripts.collect_fitness.http_get", return_value=reply):
            media = store_photo(bucket, {"url": "https://wx1.sinaimg.cn/a.jpg"}, "https://www.sina.cn/news/detail/1.html")
        self.assertTrue(media["url"].endswith(hashlib.sha256(data).hexdigest() + ".jpg"))
        self.assertEqual(bucket.put_object.call_args.args[1], data)
        self.assertEqual((media["width"], media["height"]), (145, 225))

    def test_honor_long_retry_after_without_reading_a_second_time(self):
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.status_code = 429
        reply.headers = {"Retry-After": "300"}
        reply.raise_for_status.side_effect = requests.HTTPError(response=reply)
        with patch("crawler.sources.fitness_photos.requests.get", return_value=reply) as get:
            with self.assertRaises(requests.HTTPError):
                page("https://www.instagram.com/chloe_t/")
        self.assertEqual(get.call_count, 1)
