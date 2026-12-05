from __future__ import annotations

import unittest
from unittest.mock import patch

from infra.supabase import (
    OCTOPUS_SUPABASE_URL,
    SupabaseRestClient,
    runtime_config_from_row,
    split_supported_configs,
)


class OctpSupabaseConfigTest(unittest.TestCase):
    def test_runtime_requires_the_consolidated_project(self) -> None:
        with (
            patch.dict("os.environ", {"SUPABASE_URL": "https://other.example", "SUPABASE_SERVICE_ROLE_KEY": "fixture"}),
            self.assertRaisesRegex(ValueError, "consolidated"),
        ):
            SupabaseRestClient.from_env()
        with patch.dict("os.environ", {"SUPABASE_URL": OCTOPUS_SUPABASE_URL + "/", "SUPABASE_SERVICE_ROLE_KEY": "fixture"}):
            self.assertEqual(SupabaseRestClient.from_env().url, OCTOPUS_SUPABASE_URL)

    def test_runtime_config_from_row_maps_new_admin_fields(self) -> None:
        row = {
            "id": "11111111-1111-1111-1111-111111111111",
            "name": "HackerNews",
            "scraper": "hackernews",
            "enabled": True,
            "priority": 30,
            "source_type": "NEWS",
            "sub_source_type": "hackernews",
            "item_type": "article",
            "input": {
                "source": {"feed": "newstories"},
                "fetch": {"new_n": 500},
                "filters": {"min_score": 50},
                "enrich": [],
            },
        }

        config = runtime_config_from_row(row)

        self.assertEqual(config["id"], row["id"])
        self.assertEqual(config["scraper"], "hackernews")
        self.assertEqual(config["name"], "HackerNews")
        self.assertEqual(config["source_type"], "NEWS")
        self.assertEqual(config["sub_source_type"], "hackernews")
        self.assertEqual(config["item_type"], "article")
        self.assertEqual(config["input"], row["input"])

    def test_runtime_config_from_row_accepts_json_string_input(self) -> None:
        config = runtime_config_from_row(
            {
                "name": "RSS",
                "scraper": "rss",
                "source_type": "WEBSITE",
                "sub_source_type": "openai_blog",
                "item_type": "article",
                "input": '{"source":{"url":"https://example.com/feed.xml"},"fetch":{"max_items":5},"filters":{},"enrich":[]}',
            }
        )

        self.assertEqual(config["input"]["fetch"], {"max_items": 5})

    def test_old_runtime_settings_are_ignored_without_mutating_admin_config(self) -> None:
        row = {"name": "Feed", "scraper": "rss", "source_type": "site", "sub_source_type": "feed",
               "item_type": "article", "input": {"source": {}, "fetch": {}, "filters": {}, "enrich": [], "runtime": {}}}
        config = runtime_config_from_row(row)
        self.assertNotIn("runtime", config["input"])
        self.assertIn("runtime", row["input"])

    def test_split_supported_configs_keeps_unsupported_separate(self) -> None:
        configs = [
            {"name": "GitHub Trending", "scraper": "github_trending"},
            {"name": "Legacy Twitter", "scraper": "twitter_nitter"},
        ]

        runnable, skipped = split_supported_configs(configs, {"github_trending"})

        self.assertEqual([c["name"] for c in runnable], ["GitHub Trending"])
        self.assertEqual([c["name"] for c in skipped], ["Legacy Twitter"])


if __name__ == "__main__":
    unittest.main()
