from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

from infra.supabase import SupabaseRestClient, SupabaseTable

from .models import RawItemRecord


def _payload(record: RawItemRecord) -> dict[str, Any]:
    row = asdict(record)
    for key, value in row.items():
        if isinstance(value, datetime):
            row[key] = value.replace(tzinfo=value.tzinfo or UTC).isoformat()
        elif isinstance(value, date):
            row[key] = value.isoformat()
    return row


class RawItemsDao:
    """Supabase access to dated, channel-specific observations."""

    def __init__(self, client: SupabaseRestClient):
        self.client = client

    RECORD_BATCH_SIZE = 100

    def record_collection(
        self,
        records: Sequence[RawItemRecord],
        *,
        importing: bool = False,
        batch_size: int = RECORD_BATCH_SIZE,
    ) -> int:
        if not records:
            return 0
        step = max(1, int(batch_size))
        total = 0
        for start in range(0, len(records), step):
            chunk = records[start:start + step]
            count = self.client.rpc("octp_record_observations", {
                "p_rows": [_payload(record) for record in chunk], "p_importing": importing,
            })
            if count != len(chunk):
                raise RuntimeError(f"Supabase acknowledged {count} of {len(chunk)} collection rows")
            total += count
        return total

    def seal_weekly(self, channel: str, day: str, records: Sequence[RawItemRecord]) -> int:
        return int(self.client.rpc("octp_seal_weekly", {
            "p_channel": channel, "p_date": day, "p_rows": [_payload(record) for record in records],
        }))

    def upsert(self, record: RawItemRecord) -> int:
        return self.record_collection([record])

    def upsert_many(self, records: Iterable[RawItemRecord]) -> int:
        return self.record_collection(list(records))

    def upsert_from_mapping(self, row: dict[str, Any]) -> int:
        return self.upsert(RawItemRecord.from_mapping(row))

    def upsert_many_from_mappings(self, rows: Iterable[dict[str, Any]]) -> int:
        return self.upsert_many(RawItemRecord.from_mapping(row) for row in rows)

    def upsert_from_crawler_item(self, item: Any) -> int:
        return self.upsert(RawItemRecord.from_crawler_item(item))

    def upsert_many_from_crawler_items(self, items: Iterable[Any]) -> int:
        return self.upsert_many(RawItemRecord.from_crawler_item(item) for item in items)

    def _read(self, *, sources=None, day=None, since=None, ids=None) -> list[dict[str, Any]]:
        if sources == [] or ids == []:
            return []
        rows = []
        after_id, after_source = "", ""
        page_size = 200
        while True:
            page = self.client.rpc("octp_read_observations", {
                "p_sources": sources, "p_date": day, "p_since": since, "p_ids": ids,
                "p_after_id": after_id, "p_after_source": after_source, "p_limit": page_size,
            })
            if not isinstance(page, list):
                raise TypeError("Expected a page of Octopus observations")
            for row in page:
                for key in ("created_date", "updated_date", "source_published_date"):
                    if row.get(key):
                        row[key] = datetime.fromisoformat(row[key])
            rows.extend(page)
            if len(page) < page_size:
                return rows
            after_id = page[-1]["id"]
            after_source = page[-1]["sub_source_type"] if day else ""

    def select_published_since(self, sub_source_types: Sequence[str], since: datetime) -> list[dict[str, Any]]:
        rows = self._read(sources=list(sub_source_types), since=since.astimezone(UTC).isoformat())
        return sorted(rows, key=lambda r: (r["source_published_date"], r["id"]))

    def select_by_snapshot_date(
        self, sub_source_types: Sequence[str], snapshot_date: str, *, ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._read(sources=list(sub_source_types), day=snapshot_date, ids=None if ids is None else list(ids))
        return sorted(rows, key=lambda r: (r["sub_source_type"], r["id"]))

    def select_by_ids(self, ids: Sequence[str], sub_source_types: Sequence[str] | None = None) -> list[dict[str, Any]]:
        sources = None if sub_source_types is None else list(sub_source_types)
        return self._read(sources=sources, ids=list(ids))

    def update_context_and_extra(
        self, row_id: str, context_content: dict, extra: dict, *, sub_source_type: str, snapshot_date: str,
        updated_date: datetime,
    ) -> None:
        SupabaseTable(self.client, "octp_raw_item_observations").update(
            {"id": f"eq.{row_id}", "sub_source_type": f"eq.{sub_source_type}",
             "snapshot_date": f"eq.{snapshot_date}", "updated_date": f"eq.{updated_date.isoformat()}"},
            {"context_content": context_content, "extra": extra}, require_match=True,
        )
