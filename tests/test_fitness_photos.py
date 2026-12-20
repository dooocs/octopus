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
from infra.feed_creators import configure_feed, fitness_profiles, record_checks
from scripts.collect_fitness import configuration, latest_pointers, main, projection, raw_snapshot, store_photo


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

    def test_public_profile_retries_one_timeout(self):
        response = requests.Response()
        response.status_code, response.url = 200, "https://www.sina.cn/media/123"
        response.headers["Content-Type"] = "text/html"
        response._content = b"<html><title>OK</title></html>"
        response._content_consumed = True
        with patch("crawler.sources.fitness_photos.sleep"), patch(
                "crawler.sources.fitness_photos.requests.get", side_effect=[requests.ReadTimeout(), response]) as fetch:
            self.assertEqual(page(response.url).xpath("string(//title)"), "OK")
            self.assertEqual(fetch.call_count, 2)

    def test_login_challenge_and_empty_profile_are_distinct(self):
        for path, expected in [("accounts/login/", "login page"), ("challenge/1", "verification required"),
                               ("athlete/", "owner=False, links=0, JSON scripts=0")]:
            doc = html.fromstring("<html><body>stub</body></html>", base_url="https://www.instagram.com/" + path)
            with patch("crawler.sources.fitness_photos.page", return_value=doc), self.assertRaises(ValueError) as caught:
                collect_creator(CREATORS["na-rin"], published("2026-12-15"), published("2026-12-16"))
            self.assertIn(expected, failure_summary(caught.exception))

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

        mixed = {**media, "carousel_media": [pics[0], {"media_type": 2, "image_versions2": {"candidates": [{"url": "https://test.cdninstagram.com/v.jpg"}]}}, pics[2]]}
        mixed_doc = html.fromstring('<html><head><meta property="og:url" content="https://www.instagram.com/athlete/p/code/"></head><body>'
                                    '<script type="application/json">' + json.dumps({"media": mixed}) + '</script></body></html>')
        mixed_post = parse_instagram(person, "code", mixed_doc)
        self.assertEqual([p["url"] for p in mixed_post["photos"]],
                         ["https://test.cdninstagram.com/0.jpg", "https://test.cdninstagram.com/2.jpg"])

        video_only = {**media, "carousel_media": [{"media_type": 2}]}
        video_doc = html.fromstring('<html><head><meta property="og:url" content="https://www.instagram.com/athlete/p/code/"></head><body>'
                                    '<script type="application/json">' + json.dumps({"media": video_only}) + '</script></body></html>')
        self.assertIsNone(parse_instagram(person, "code", video_doc))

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

    def test_database_profile_works_without_a_repository_entry(self):
        config = configuration("2026-12-01T00:00+08:00")
        row = {"creator_key": "new-runner", "platform": "instagram", "account": "new_runner",
               "profile_url": "https://www.instagram.com/new_runner/", "name": "Runner", "tag": "跑步",
               "lookback_hours": 24, "enrolled_at": "2026-12-12T01:00:00+08:00"}
        with patch("infra.feed_creators.SupabaseTable") as table:
            table.return_value.select.return_value = [row]
            roster = configure_feed(MagicMock(), config)
            self.assertEqual(config["input"]["source"], {"creators": ["new-runner"]})
        profiles = fitness_profiles(roster)
        ctx = RunContext("2026-12-13", state={"feed_profiles": profiles})
        with patch("crawler.sources.fitness_photos.collect_creator", return_value=[]) as collect:
            FitnessPhotos().discover(ctx, ScraperConfig.from_mapping(config))
        self.assertEqual(collect.call_args.args[:2], (profiles["new-runner"], published("2026-12-11T01:00:00+08:00")))
        self.assertNotIn("feed_profiles", ctx.state)
        self.assertIn("new-runner", ctx.state["checked_through"])
        with self.assertRaises(ValueError):
            fitness_profiles([{**row, "profile_url": "https://example.org/new_runner/"}])
        client = MagicMock()
        client.rpc.return_value = 1
        record_checks(client, roster, row["enrolled_at"], {}, {})
        self.assertEqual(client.rpc.call_args.args[1]["p_checks"], [{"key": "new-runner", "error": None, "posts": 0}])

    def test_database_only_creator_reaches_archive_and_status_without_real_writes(self):
        config = {**configuration("2026-12-01T00:00+08:00"), "id": "fitness"}
        creator = {"creator_key": "new-runner", "platform": "instagram", "account": "new_runner",
                   "profile_url": "https://www.instagram.com/new_runner/", "name": "Runner", "tag": "跑步",
                   "lookback_hours": 24, "enrolled_at": "2026-12-12T01:00:00+08:00"}
        tables, posts, client = MagicMock(), MagicMock(), MagicMock()
        tables.select.return_value = [config]
        posts.select.return_value = []
        client.fetch_scraper_state.return_value = {"checked_through": {"paused": "2026-12-02"}}
        client.read_x_windows.return_value = ()
        client.rpc.return_value = 1
        photo = {"url": "https://example.cdninstagram.com/1.jpg"}
        def read(person, start, until):
            from crawler.sources.fitness_photos import photo_record
            return [photo_record(person, {"source": person["profile"] + "p/test/", "published": until.isoformat(),
                                          "caption": "Running", "photos": [photo]})]
        with (patch("sys.argv", ["collect_fitness"]),
              patch("scripts.collect_fitness.SupabaseRestClient.from_env", return_value=client),
              patch("scripts.collect_fitness.SupabaseTable", side_effect=[tables, posts]),
              patch("scripts.collect_fitness._get_bucket"),
              patch("infra.feed_creators.active_creators", return_value=[creator]),
              patch("crawler.core.runner.get_adapter", return_value=FitnessPhotos),
              patch("crawler.sources.fitness_photos.collect_creator", side_effect=read),
              patch("scripts.collect_fitness.store_photo", return_value={**photo, "width": 60, "height": 80, "alt": ""}),
              patch("scripts.collect_fitness.SupabaseOutput") as out,
              patch("scripts.collect_fitness.translate_recent_fitness", return_value=(0, set())),
              patch("scripts.collect_fitness.emit_changed") as emit):
            main()
        out.return_value.write.assert_called_once()
        event, pointer = [call.args[0][0] for call in posts.upsert.call_args_list]
        self.assertEqual((event["id"], pointer["id"]), ("fitness-post:new-runner:test", "fitness:new-runner"))
        self.assertEqual((event["display_name"], event["media"][0]["tag"]), ("Runner", "跑步"))
        checks = client.rpc.call_args.args[1]["p_checks"]
        self.assertEqual(checks, [{"key": "new-runner", "error": None, "posts": 1}])
        state = client.upsert_scraper_state.call_args.args[0]["state"]
        self.assertEqual(set(state["checked_through"]), {"new-runner", "paused"})
        self.assertNotIn("feed_profiles", state)
        emit.assert_called_once_with(True)

    def test_latest_post_pointers_include_creators_after_the_first_hundred(self):
        table = MagicMock()
        table.select.side_effect = [[{"id": f"fitness:{i:03d}"} for i in range(100)], [{"id": "fitness:100"}]]
        self.assertEqual(len(latest_pointers(table)), 101)
        self.assertEqual(table.select.call_args.args[0]["offset"], "100")

    def test_x_feed_uses_enabled_roster_and_leaves_unrelated_channels_alone(self):
        with patch("infra.feed_creators.SupabaseTable") as table:
            table.return_value.select.return_value = [{"account": "runner"}]
            self.assertIsNone(configure_feed(None, {"sub_source_type": "x_daily"}))
            table.assert_not_called()
            config = {"sub_source_type": "x_feed_accounts", "input": {"fetch": {"max_pages": 3}}}
            configure_feed(None, config)
            self.assertEqual(config["input"], {"fetch": {"max_pages": 3}, "source": {"watch_accounts": ["runner"]}})
            self.assertEqual(table.return_value.select.call_args.args[0]["platform"], "eq.x")

    def test_platform_throttling_does_not_advance_failed_accounts_or_block_other_sites(self):
        config = configuration("2026-12-10T00:00+08:00")
        config["input"]["source"] = {"creators": ["na-rin", "yuri-nakajima", "chen-nuanyang"]}
        response = requests.Response()
        response.status_code, response.url = 429, "https://www.instagram.com/rrin___175/"
        def collect(person, start, end):
            if person["platform"] == "instagram":
                raise requests.HTTPError(response=response)
            return []
        ctx = RunContext("2026-12-13", state={"checked_through": {"na-rin": "2026-12-11"}})
        with patch("crawler.sources.fitness_photos.collect_creator", side_effect=collect) as read:
            FitnessPhotos().discover(ctx, ScraperConfig.from_mapping(config))
        self.assertEqual(read.call_count, 2)
        self.assertEqual(ctx.state["checked_through"]["na-rin"], "2026-12-11")
        self.assertNotIn("yuri-nakajima", ctx.state["checked_through"])
        self.assertIn("chen-nuanyang", ctx.state["checked_through"])
        self.assertIn("deferred", ctx.state["feed_errors"]["yuri-nakajima"])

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
        creators = [{**r, "creator_key": r["key"], "profile_url": r["profile"], "lookback_hours": 24,
                     "enrolled_at": "2026-12-10T00:00+08:00"} for r in SUBSCRIPTIONS.values()]
        configs, posts = MagicMock(), MagicMock()
        configs.select.return_value = [row]
        posts.select.return_value = []
        with patch("sys.argv", ["collect_fitness", "--bootstrap"]), patch("scripts.collect_fitness.SupabaseRestClient.from_env"), \
                patch("infra.feed_creators.active_creators", return_value=creators), \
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

    def test_local_instagram_window_skips_remote_http_for_covered_creator(self):
        from datetime import datetime
        from crawler.sources.fitness_photos import SHANGHAI
        now = datetime.now(SHANGHAI).replace(microsecond=0)
        config = {**configuration((now - timedelta(days=3)).isoformat()), "id": "fit-1"}
        config["input"]["source"] = {"creators": ["na-rin"]}
        end = now - timedelta(minutes=3)
        start = now - timedelta(days=5)
        window = {
            "config_id": "fit-1",
            "kind": "instagram",
            "targets": ["na-rin"],
            "start_at": start.isoformat(),
            "end_at": end.isoformat(),
            "items": [{
                "post_id": "DhFp7llHebs",
                "source": "https://www.instagram.com/rrin___175/p/DhFp7llHebs/",
                "published": (end - timedelta(hours=1)).isoformat(),
                "caption": "Gym day",
                "photos": [{"url": "https://scontent.cdninstagram.com/p1.jpg", "alt": "photo"}],
            }],
        }
        ctx = RunContext(now.date().isoformat(), state={}, local_windows=(window,))
        with patch("crawler.sources.fitness_photos.collect_creator") as remote:
            rows = FitnessPhotos().discover(ctx, ScraperConfig.from_mapping(config))
        remote.assert_not_called()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].url, "https://www.instagram.com/rrin___175/p/DhFp7llHebs/")
        self.assertEqual(ctx.state["checked_through"]["na-rin"], end.isoformat())
