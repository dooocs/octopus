from __future__ import annotations

from contextlib import AbstractContextManager

from infra.supabase import SupabaseRestClient

from .models import RawItemRecord
from .raw_items import RawItemsDao


class OctopusDao(AbstractContextManager):
    """The REST transport owns each connection; retaining the context API is safe."""

    def __exit__(self, exc_type, exc, traceback) -> None:
        pass

    def __init__(self, client: SupabaseRestClient):
        self.raw_items = RawItemsDao(client)

    @classmethod
    def from_env(cls) -> OctopusDao:
        return cls(SupabaseRestClient.from_env())

    def upsert_raw_item(self, record: RawItemRecord) -> int:
        return self.raw_items.upsert(record)

    def upsert_raw_items(self, records: list[RawItemRecord]) -> int:
        return self.raw_items.upsert_many(records)
