import unittest
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.reviewed_photos import ReviewedPhotoAdapter
from crawler.sources.spec_helpers import default_input


class WeeklyPhotoTest(unittest.TestCase):
    def test_known_source_and_preview_have_no_media_side_effects(self):
        photo = {"src": "https://upload.wikimedia.org/a.jpg", "source_url": "https://commons.wikimedia.org/wiki/File:A",
                 "caption": "猫", "credit": "摄影师", "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/"}
        config = {"id": None, "name": "Pets", "scraper": "reviewed_photos", "enabled": True,
                  "source_type": "editorial", "sub_source_type": "pets", "item_type": "photo", "input_schema_version": 1,
                  "input": default_input(source={"slot": "pet", "photos": [photo, photo]}, fetch={"limit": 2})}
        with patch("crawler.sources.reviewed_photos.archive_media") as archive:
            result = run_config(config, "2026-12-09", state={})
            self.assertEqual(len(result.rows), 1)
            self.assertEqual(result.rows[0]["context_content"]["credit"], "摄影师")
            self.assertEqual(run_config(config, "2026-12-09", state={"known_sources": [photo["source_url"]]}).rows, [])
            archive.assert_not_called()

    def test_adapter_contract_requires_a_slot_and_list(self):
        source = ReviewedPhotoAdapter.spec.input_schema["properties"]["source"]
        self.assertEqual(set(source["required"]), {"slot", "photos"})
