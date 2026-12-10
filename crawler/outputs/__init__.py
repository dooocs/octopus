from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from infra.dao import OctopusDao, RawItemRecord
from infra.supabase import SupabaseRestClient

__all__ = ["JsonlOutput", "SupabaseOutput"]


class JsonlOutput:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def reset(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def write(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False, default=str))
                f.write("\n")
        return len(rows)


class SupabaseOutput:
    def __init__(self, client: SupabaseRestClient) -> None:
        self.dao = OctopusDao(client)

    def write(self, rows: list[dict[str, Any]]) -> int:
        records = [RawItemRecord.from_mapping(row) for row in rows]
        if not records:
            return 0
        return self.dao.raw_items.record_collection(records)

    def write_weekly(self, channel: str, day: str, rows: list[dict[str, Any]]) -> int:
        return self.dao.raw_items.seal_weekly(channel, day, [RawItemRecord.from_mapping(row) for row in rows])
