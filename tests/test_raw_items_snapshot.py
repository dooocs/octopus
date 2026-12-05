import unittest
from dataclasses import asdict
from unittest.mock import Mock, patch

from crawler.core.contracts import raw_item_id_from_url
from scripts.import_legacy_raw_items import (
    Verification,
    import_rows,
    normalized_record,
    verify_rows,
)
from scripts.sync_raw_items_snapshot import main


class RawStorageTest(unittest.TestCase):
    def test_preview_refresh_calls_single_dated_rpc(self):
        with patch("scripts.sync_raw_items_snapshot.SupabaseRestClient.from_env") as get_client, \
             patch("sys.argv", ["snapshot", "--date", "2026-12-05"]):
            main()
        get_client.return_value.rpc.assert_called_once_with("octp_refresh_raw_snapshot", {"p_date": "2026-12-05"})

    def test_legacy_import_normalizes_id_json_and_batches(self):
        dao = Mock()
        dao.raw_items.record_collection.side_effect = lambda rows, importing: len(rows)
        row = {"id": "legacy", "url": "https://example.com/item", "title": "Item", "source_type": "site",
               "sub_source_type": "channel", "item_type": "article", "updated_date": "2026-12-05T00:00:00",
               "created_date": "2026-12-04T00:00:00", "snapshot_date": "2026-12-05", "metrics": '{"stars":1}'}
        self.assertEqual(import_rows([row] * 101, dao), 101)
        calls = dao.raw_items.record_collection.call_args_list
        self.assertEqual([len(c.args[0]) for c in calls], [100, 1])
        self.assertTrue(all(c.kwargs["importing"] for c in calls))
        record = calls[0].args[0][0]
        self.assertEqual(record.id, raw_item_id_from_url(row["url"]))
        self.assertEqual(record.metrics, {"stars": 1})

    def test_verify_reads_each_dated_channel_and_reports_content_differences(self):
        dao = Mock()
        source = [
            {"url": f"https://example.test/{index}", "source_type": "NEWS", "sub_source_type": channel,
             "item_type": "article", "title": "Original", "snapshot_date": day,
             "updated_date": "2026-12-05T00:00:00Z", "created_date": "2026-12-04T00:00:00Z"}
            for index, channel, day in [(0, "a", "2026-12-04"), (0, "b", "2026-12-04"),
                                        (0, "a", "2026-12-05"), (1, "a", "2026-12-05"), (2, "b", "2026-12-04")]
        ]
        source[4]["updated_date"] = "2026-12-05T00:00:00.567916Z"
        stored = [asdict(normalized_record(row)) for row in [*source[:3], source[4]]]
        stored[1]["updated_date"] = "2026-12-06T01:00:00+00:00"
        stored[2]["content"] = "changed"
        stored[3]["updated_date"] = "2026-12-05T00:00:00.568Z"
        dao.raw_items.select_by_snapshot_date.side_effect = lambda sources, day, ids: [
            row for row in stored if row["sub_source_type"] in sources
            and row["snapshot_date"].isoformat() == day and row["id"] in ids
        ]

        result = verify_rows(source, dao)

        self.assertEqual(result, Verification(matched=1, newer=1, missing=1, different=1, legacy_precision=1, examples=[
            f"2026-12-05 a {stored[2]['id']} content",
            f"2026-12-05 a {raw_item_id_from_url(source[3]['url'])} missing",
        ]))
        self.assertEqual(dao.raw_items.select_by_snapshot_date.call_count, 3)
        dao.raw_items.record_collection.assert_not_called()
