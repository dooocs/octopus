from __future__ import annotations

from unittest.mock import Mock
import unittest
from datetime import date, datetime, timezone

from crawler.core.contracts import raw_item_id_from_url
from infra.dao import RawItemRecord, RawItemsDao
from crawler.core.contracts import RawItem


class RawItemsDaoTest(unittest.TestCase):
    def test_record_from_crawler_item_normalizes_contract_fields(self) -> None:
        item = RawItem(
            title="Demo",
            original_url="https://example.com/demo",
            source_name="Example",
            source_type="website",
            item_type="article",
            body_text="Main body",
            raw_metrics={"views": 10},
            extra={"context_content": {"summary": "Short"}, "source_tag": "example"},
            published_at=datetime(2026, 6, 6, 8, tzinfo=timezone.utc),
            snapshot_date="2026-06-06",
            scraper_slug="example_rss",
        )

        record = RawItemRecord.from_crawler_item(item)

        self.assertEqual(record.id, raw_item_id_from_url("https://example.com/demo"))
        self.assertEqual(record.url, "https://example.com/demo")
        self.assertEqual(record.sub_source_type, "example_rss")
        self.assertEqual(record.item_type, "article")
        self.assertEqual(record.content, "Main body")
        self.assertEqual(record.context_content, {"summary": "Short"})
        self.assertEqual(record.metrics, {"views": 10})
        self.assertEqual(record.source_published_date, datetime(2026, 6, 6, 8))
        self.assertEqual(record.snapshot_date, date(2026, 6, 6))

    def test_raw_items_upsert_serializes_json_params(self) -> None:
        db = Mock()
        db.rpc.return_value = 1
        dao = RawItemsDao(db)
        record = RawItemRecord(
            id="abc",
            url="https://example.com/demo",
            source_type="website",
            sub_source_type="example",
            item_type="article",
            author_id=None,
            author_url=None,
            created_date=datetime(2026, 6, 6, 1),
            updated_date=datetime(2026, 6, 6, 2),
            source_published_date=None,
            snapshot_date=date(2026, 6, 6),
            title="Demo",
            metrics={"views": 10},
            content="Main body",
            context_content={"summary": "Short"},
            extra={"feed_url": "https://example.com/feed"},
            scrape_config_snapshot={"max_items": 10},
        )

        affected = dao.upsert(record)

        self.assertEqual(affected, 1)
        name, payload = db.rpc.call_args.args
        self.assertEqual(name, "octp_record_observations")
        row = payload["p_rows"][0]
        self.assertEqual(row["snapshot_date"], "2026-06-06")
        self.assertEqual(row["created_date"], "2026-06-06T01:00:00+00:00")
        self.assertEqual(row["metrics"], {"views": 10})
        self.assertEqual(row["context_content"], {"summary": "Short"})
        self.assertEqual(row["extra"], {"feed_url": "https://example.com/feed"})
        self.assertEqual(row["scrape_config_snapshot"], {"max_items": 10})
        db.rpc.return_value = 0
        with self.assertRaisesRegex(RuntimeError, "acknowledged"):
            dao.upsert(record)


if __name__ == "__main__":
    unittest.main()
