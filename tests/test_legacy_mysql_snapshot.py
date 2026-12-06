import unittest
from unittest.mock import Mock

from crawler.core.contracts import raw_item_id_from_url
from scripts.legacy_mysql_snapshot import copy_originals, mysql_snapshot, observation_rows, verify_originals


class LegacySnapshotTest(unittest.TestCase):
    def test_colliding_urls_keep_every_original_and_select_the_latest_version(self):
        url = "https://example.test/shared"
        first = {"id": raw_item_id_from_url(url), "url": url, "snapshot_date": "2026-12-05",
                 "sub_source_type": "site", "updated_date": "2026-12-05T00:00:00", "content": "",
                 "metrics": '{"score":2}'}
        later = {**first, "id": "historical", "updated_date": "2026-12-05T01:00:00", "content": "update"}
        tied = {**first, "id": "tie", "content": "same time"}
        archive = Mock()
        with mysql_snapshot([first, later]) as db:
            self.assertEqual([r["id"] for r in observation_rows(db)], ["historical"])
            self.assertEqual(copy_originals(db, archive), 2)
            stored = archive.upsert.call_args.args[0]
            self.assertEqual(stored[0]["payload"]["content"], "")
            self.assertEqual(stored[0]["payload"]["metrics"], {"score": 2})
            archive.select.return_value = stored
            self.assertEqual(verify_originals(db, archive), 2)
            archive.select.return_value = stored[:1]
            with self.assertRaisesRegex(ValueError, "mismatch"):
                verify_originals(db, archive)
        with mysql_snapshot([tied, first]) as db:
            self.assertEqual([r["id"] for r in observation_rows(db)], [first["id"]])
