"""Stream a consistent MySQL snapshot into a private local staging file."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from itertools import batched
from pathlib import Path

from crawler.core.contracts import raw_item_id_from_url
from infra.supabase import SupabaseTable

JSON_FIELDS = ("metrics", "context_content", "extra", "scrape_config_snapshot")


def _json_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Unsupported legacy value: {type(value).__name__}")


@contextmanager
def mysql_snapshot(rows: Iterable[dict]):
    with tempfile.TemporaryDirectory() as temp, closing(sqlite3.connect(Path(temp) / "raw.sqlite")) as db:
        db.execute("""create table original(
            legacy_id text primary key, day text, channel text, id text, updated text, payload text
        ) without rowid""")
        for source in rows:
            row = dict(source)
            for key in JSON_FIELDS:
                if isinstance(row.get(key), (str, bytes)):
                    row[key] = json.loads(row[key])
            payload = json.dumps(row, default=_json_datetime, ensure_ascii=False)
            key = raw_item_id_from_url(row["url"])
            updated = row["updated_date"]
            timestamp = _json_datetime(updated) if isinstance(updated, datetime) else str(updated)
            db.execute("insert into original values(?,?,?,?,?,?)",
                       (row["id"], str(row["snapshot_date"]), row["sub_source_type"], key, timestamp, payload))
        db.execute("create index original_observation on original(day,channel,id,updated desc)")
        db.commit()
        yield db


def originals(db) -> Iterator[dict]:
    for (payload,) in db.execute("select payload from original order by legacy_id"):
        yield json.loads(payload)


def observation_rows(db) -> Iterator[dict]:
    # Preserve every source row in the legacy archive. The current collection
    # format has one observation per URL, day and channel. Prefer the latest
    # source update, then its canonical ID and finally a stable legacy ID.
    query = """select payload from (
        select *, row_number() over (
            partition by day, channel, id order by updated desc, (legacy_id=id) desc, legacy_id
        ) as position from original
    ) where position=1 order by day,channel,id"""
    for (payload,) in db.execute(query):
        yield json.loads(payload)


def copy_originals(db, table: SupabaseTable) -> int:
    count = 0
    for batch in batched(originals(db), 100):
        table.upsert([{"legacy_id": row["id"], "payload": row} for row in batch], on_conflict="legacy_id")
        count += len(batch)
    return count


def verify_originals(db, table: SupabaseTable) -> int:
    count = 0
    for batch in batched(originals(db), 100):
        ids = ",".join(json.dumps(str(row["id"])) for row in batch)
        stored = table.select({"select": "legacy_id,payload", "legacy_id": f"in.({ids})"})
        by_id = {r["legacy_id"]: r["payload"] for r in stored}
        for row in batch:
            if by_id.get(row["id"]) != row:
                raise ValueError(f"Legacy MySQL archive mismatch at ID {row['id']}")
        count += len(batch)
    return count
