import importlib
import json
import unittest
from datetime import date
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.shutdowns import CATALOG, DEFAULT_SOURCES, TAG, default_config_rows, module_name
from crawler.sources.shutdowns.page import extract_effective_date
from crawler.sources.shutdowns.worker import execute

DAY = "2026-12-24"

SAMPLES = {
    "killedbyai": json.dumps(
        [
            {
                "name": "Sora Legacy API",
                "slug": "sora-legacy-api",
                "dateOpen": "2024-12-09",
                "dateClose": "2026-12-24",
                "dateAdded": "2026-12-24",
                "description": "Legacy video generation API retired in favor of v2.",
                "type": "model",
                "causeOfDeath": "Superseded by newer model",
                "killedBy": "OpenAI",
                "deathType": "model-upgrade",
                "link": "https://platform.openai.com/docs/deprecations",
                "replacement": "Sora v2 API",
            },
            {
                "name": "Ancient AI Tool",
                "slug": "ancient-ai-tool",
                "dateOpen": "2020-01-01",
                "dateClose": "2023-05-01",
                "dateAdded": "2023-05-02",
                "description": "Old tool outside window.",
                "type": "app",
                "killedBy": "Market",
                "link": "https://example.com/old",
            },
        ]
    ),
    "killedbyai_upcoming": json.dumps(
        [
            {
                "name": "HelperBot Studio",
                "dateAnnounced": "2026-12-24",
                "dateShutdown": "2027-02-01",
                "description": "Standalone studio shutting down; users migrate to workspace.",
                "replacement": "HelperBot Workspace",
                "killedBy": "HelperBot Inc.",
                "link": "https://helperbot.example/blog/sunset",
                "graveyardSlug": "helperbot-studio",
            }
        ]
    ),
    "killedbygoogle": json.dumps(
        [
            {
                "name": "Google Legacy Cast",
                "dateOpen": "2018-05-01",
                "dateClose": "2026-12-24",
                "link": "https://9to5google.com/2026/12/24/google-legacy-cast-shutdown/",
                "description": "Google Legacy Cast was a media casting service.",
                "type": "service",
            },
            {
                "name": "Google Reader",
                "dateOpen": "2005-10-07",
                "dateClose": "2013-07-01",
                "link": "https://en.wikipedia.org/wiki/Google_Reader",
                "description": "Google Reader was an RSS aggregator.",
                "type": "service",
            },
        ]
    ),
    "killedbymicrosoft": json.dumps(
        [
            {
                "name": "Microsoft Classic Notes",
                "dateOpen": "2019-03-01",
                "dateClose": "2026-12-26",
                "link": "https://learn.microsoft.com/en-us/lifecycle/announcements/classic-notes",
                "description": "Microsoft Classic Notes was a lightweight note-taking app.",
                "type": "app",
            }
        ]
    ),
    "ithome": """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>IT之家</title>
  <item>
    <title>某热门二次元手游国服宣布将于 2026 年 12 月 31 日正式停服</title>
    <link>https://www.ithome.com/0/999/101.htm</link>
    <pubDate>Thu, 24 Dec 2026 02:30:00 +0000</pubDate>
    <description>官方发布停运公告，将于 2026 年 12 月 31 日关闭游戏服务器并开放退款通道。</description>
  </item>
  <item>
    <title>某手游 12 月 24 日停服维护 2 小时更新公告</title>
    <link>https://www.ithome.com/0/999/102.htm</link>
    <pubDate>Thu, 24 Dec 2026 01:00:00 +0000</pubDate>
    <description>例行停服维护，维护结束后可正常登录。</description>
  </item>
  <item>
    <title>新款旗舰手机发布：续航升级</title>
    <link>https://www.ithome.com/0/999/103.htm</link>
    <pubDate>Thu, 24 Dec 2026 01:10:00 +0000</pubDate>
    <description>无关普通新闻。</description>
  </item>
</channel></rss>""",
    "36kr": """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>36氪</title>
  <item>
    <title>某垂直社区 App 宣布今日正式停止运营并下线</title>
    <link>https://36kr.com/p/309999999</link>
    <pubDate>Thu, 24 Dec 2026 03:00:00 +0000</pubDate>
    <description>因业务调整，产品自今日起正式下线，用户可在一个月内导出个人数据。</description>
  </item>
  <item>
    <title>A股收盘跌 1.2%，线下门店关闭潮引关注</title>
    <link>https://36kr.com/p/309999998</link>
    <pubDate>Thu, 24 Dec 2026 03:10:00 +0000</pubDate>
    <description>股市收盘及传统线下门店关闭。</description>
  </item>
</channel></rss>""",
    "sspai": """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>少数派</title>
  <item>
    <title>老牌稍后阅读应用 ReadBox 宣布将于 2027 年 1 月 15 日关停，附迁移方案</title>
    <link>https://sspai.com/post/99988</link>
    <pubDate>Thu, 24 Dec 2026 04:00:00 +0000</pubDate>
    <description>团队公告 ReadBox 将于 2027 年 1 月 15 日停止服务，支持导出书签。</description>
  </item>
</channel></rss>""",
    "v2ex": json.dumps(
        [
            {
                "id": 1122334,
                "title": "某免费图床服务宣布今日正式关停，请尽快备份图片",
                "url": "https://www.v2ex.com/t/1122334",
                "content": "官网发公告了，2026-12-24 停止服务并清理对象存储。",
                "created": 1798081200,
            },
            {
                "id": 1122335,
                "title": "如何关闭 macOS 系统更新通知弹窗？",
                "url": "https://www.v2ex.com/t/1122335",
                "content": "每天弹提醒很烦。",
                "created": 1798081260,
            },
        ]
    ),
    "hn": json.dumps(
        {
            "hits": [
                {
                    "objectID": "48900111",
                    "title": "Acme Cloud DB is shutting down on March 1, 2027",
                    "url": "https://acme.example/blog/sunsetting-cloud-db",
                    "story_text": "",
                    "points": 182,
                    "created_at": "2026-12-24T04:15:00Z",
                },
                {
                    "objectID": "48900112",
                    "title": "Show HN: Build faster SQLite apps",
                    "url": "https://example.org/sqlite",
                    "story_text": "",
                    "points": 45,
                    "created_at": "2026-12-24T04:10:00Z",
                },
            ]
        }
    ),
    "github_changelog": """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>GitHub Changelog</title>
  <item>
    <title>Deprecation of legacy Actions runner image ubuntu-20.04 on December 31, 2026</title>
    <link>https://github.blog/changelog/2026-12-24-ubuntu-20-deprecation/</link>
    <pubDate>Thu, 24 Dec 2026 02:00:00 +0000</pubDate>
    <description>The ubuntu-20.04 runner image will be retired on December 31, 2026.</description>
  </item>
</channel></rss>""",
    "theverge": """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>The Verge</title>
  <entry>
    <title>StreamPlay is shutting down its cloud game service today</title>
    <link rel="alternate" href="https://www.theverge.com/2026/12/24/streamplay-shutting-down" />
    <published>2026-12-24T03:30:00Z</published>
    <summary>StreamPlay officially ends service today after four years.</summary>
  </entry>
</feed>""",
    "techcrunch": """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>TechCrunch</title>
  <item>
    <title>AI scheduling startup CalPulse is shutting down after failing to raise Series B</title>
    <link>https://techcrunch.com/2026/12/24/calpulse-shutting-down/</link>
    <pubDate>Thu, 24 Dec 2026 05:00:00 +0000</pubDate>
    <description>CalPulse announced today it will shut down its service on January 31, 2027.</description>
  </item>
</channel></rss>""",
}


def config_for(site: str) -> dict:
    for row in default_config_rows():
        if row["sub_source_type"] == f"shutdowns_{site}":
            return row
    raise KeyError(site)


class TestShutdownParsers(unittest.TestCase):
    def test_catalog_matches_default_sources_and_samples(self):
        self.assertEqual(set(CATALOG), set(DEFAULT_SOURCES))
        self.assertEqual(set(CATALOG), set(SAMPLES))
        self.assertEqual(len(default_config_rows()), len(CATALOG))

    def test_all_twelve_site_parsers_produce_valid_raw_items(self):
        for site in sorted(CATALOG):
            with (
                self.subTest(site=site),
                patch("crawler.sources.shutdowns.adapter.isolated", side_effect=execute),
                patch("crawler.sources.shutdowns.worker.download", return_value=SAMPLES[site].encode("utf-8")),
            ):
                mod = importlib.import_module("crawler.sources.shutdowns.sites." + module_name(site))
                self.assertTrue(getattr(mod, "HOST", ""))
                result = run_config(config_for(site), DAY)
                self.assertEqual(len(result.rows), 1, f"Expected 1 clean item for {site}, got {result.rows}")
                row = result.rows[0]
                self.assertEqual(row["sub_source_type"], f"shutdowns_{site}")
                self.assertEqual(row["extra"]["source_tag"], TAG)
                self.assertEqual(row["extra"]["catalog_id"], CATALOG[site])
                meta = row["context_content"]["shutdown"]
                self.assertFalse(meta["verified"])
                self.assertIn(meta["source_kind"], ("registry", "official", "media", "community"))

    def test_date_extractor_prefers_shutdown_date_over_launch_date(self):
        today = date(2026, 12, 24)
        text = "该产品自 2018 年 5 月 20 日公测上线以来已有 8 年，将于 2026 年 12 月 31 日正式停服。"
        self.assertEqual(extract_effective_date(text, today), date(2026, 12, 31))
        self.assertEqual(
            extract_effective_date("Service announced it is shutting down on January 15, 2027.", today),
            date(2027, 1, 15),
        )
        self.assertEqual(extract_effective_date("某应用今日正式停止运营", today), today)
        self.assertEqual(
            extract_effective_date("StreamPlay is shutting down its cloud game service today", today),
            today,
        )


if __name__ == "__main__":
    unittest.main()
