"""Copy remaining legacy MySQL observations or an archived JSONL into Supabase."""
import argparse
import json
import os
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, field, fields
from datetime import date, datetime, timedelta
from itertools import batched
from pathlib import Path

from dotenv import load_dotenv

from crawler.core.contracts import raw_item_id_from_url
from infra.dao import OctopusDao, RawItemRecord
from infra.supabase import SupabaseTable
from scripts.legacy_mysql_snapshot import copy_originals, mysql_snapshot, observation_rows, verify_originals


def legacy_rows() -> Iterator[dict]:
    import pymysql
    from pymysql.cursors import SSDictCursor

    ca = os.getenv("OCTOPUS_RDS_SSL_CA")
    with pymysql.connect(
        host=os.environ["OCTOPUS_RDS_HOST"],
        port=int(os.getenv("OCTOPUS_RDS_PORT") or 3306),
        user=os.environ["OCTOPUS_RDS_USER"],
        password=os.environ["OCTOPUS_RDS_PASSWORD"],
        database=os.environ["OCTOPUS_RDS_DATABASE"],
        charset="utf8mb4",
        ssl={"ca": ca} if ca else None,
        cursorclass=SSDictCursor,
    ) as connection, connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        columns = ", ".join(f"`{field.name}`" for field in fields(RawItemRecord))
        cursor.execute(f"SELECT {columns} FROM raw_items ORDER BY id")
        yield from cursor


def normalized_record(row: dict) -> RawItemRecord:
    row = dict(row)
    for key in ("metrics", "context_content", "extra", "scrape_config_snapshot"):
        if isinstance(row.get(key), (str, bytes)):
            row[key] = json.loads(row[key]) if row[key] else None
    row["id"] = raw_item_id_from_url(row["url"])
    return RawItemRecord.from_mapping(row)


def import_rows(rows: Iterable[dict], dao: OctopusDao) -> int:
    count = 0
    for batch in batched(map(normalized_record, rows), 100):
        count += dao.raw_items.record_collection(batch, importing=True)
    return count


@dataclass
class Verification:
    matched: int = 0
    newer: int = 0
    missing: int = 0
    different: int = 0
    legacy_precision: int = 0
    examples: list[str] = field(default_factory=list)


def same_legacy_timestamp(left: object, right: object) -> bool:
    """The old MySQL table and Supabase preview retained milliseconds."""
    if not isinstance(left, datetime) or not isinstance(right, datetime):
        return False
    coarse, fine = (left, right) if left.microsecond % 1000 == 0 else (right, left)
    if coarse.microsecond % 1000:
        return False
    truncated = fine.replace(microsecond=fine.microsecond // 1000 * 1000)
    rounded = truncated + timedelta(milliseconds=int(fine.microsecond % 1000 >= 500))
    return coarse in (truncated, rounded)


def verify_rows(rows: Iterable[dict], dao: OctopusDao) -> Verification:
    result = Verification()
    for batch in batched(map(normalized_record, rows), 100):
        by_channel: dict[tuple[date, str], list[RawItemRecord]] = defaultdict(list)
        for record in batch:
            by_channel[record.snapshot_date, record.sub_source_type].append(record)
        for (day, channel), records in by_channel.items():
            stored = dao.raw_items.select_by_snapshot_date([channel], day.isoformat(), ids=[r.id for r in records])
            by_id = {row["id"]: RawItemRecord.from_mapping(row) for row in stored}
            for expected in records:
                actual = by_id.get(expected.id)
                if actual is None:
                    result.missing += 1
                    detail = "missing"
                elif actual == expected:
                    result.matched += 1
                    continue
                elif actual.updated_date > expected.updated_date and not same_legacy_timestamp(actual.updated_date, expected.updated_date):
                    result.newer += 1
                    continue
                else:
                    changes = [f.name for f in fields(expected) if getattr(expected, f.name) != getattr(actual, f.name)]
                    if all(same_legacy_timestamp(getattr(expected, key), getattr(actual, key)) for key in changes):
                        result.legacy_precision += 1
                        continue
                    result.different += 1
                    detail = ",".join(changes)
                if len(result.examples) < 10:
                    result.examples.append(f"{day} {channel} {expected.id} {detail}")
    return result


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--mysql", action="store_true", help="Use a read-only account on the former database")
    source.add_argument("--jsonl", type=Path, help="Archived raw_items JSONL file")
    parser.add_argument("--verify-only", action="store_true", help="Compare every source row with Supabase without writing")
    args = parser.parse_args()
    dao = OctopusDao.from_env()
    def process(rows):
        if args.verify_only:
            result = verify_rows(rows, dao)
            print(f"matched={result.matched} legacy_precision={result.legacy_precision} newer={result.newer} "
                  f"missing={result.missing} different={result.different}")
            for example in result.examples:
                print(example)
            if result.missing or result.different:
                raise SystemExit(1)
        else:
            count = import_rows(rows, dao)
            print(f"Legacy observations acknowledged by Supabase: {count}")

    if args.mysql:
        archive = SupabaseTable(dao.raw_items.client, "octp_legacy_raw_items")
        with closing(legacy_rows()) as source_rows, mysql_snapshot(source_rows) as db:
            archive_count = verify_originals(db, archive) if args.verify_only else copy_originals(db, archive)
            print(f"Original MySQL rows {'verified' if args.verify_only else 'archived'}: {archive_count}")
            process(observation_rows(db))
    else:
        with args.jsonl.open(encoding="utf-8") as stream:
            process(json.loads(line) for line in stream if line.strip())


if __name__ == "__main__":
    main()
