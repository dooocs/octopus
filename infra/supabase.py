from __future__ import annotations

import json
import os
from typing import Any, Iterable

from infra.gateways.http_transport import http_delete, http_get, http_patch, http_post

OCTOPUS_SUPABASE_URL = "https://spb-bp1i9c0v2h0d8a82.supabase.opentrust.net"

CONFIG_TABLE = "octp_scraper_configs"
LOG_TABLE = "octp_scraper_logs"
RUN_TABLE = "octp_scrape_runs"
TASK_TABLE = "octp_scrape_tasks"
STATE_TABLE = "octp_scraper_state"


def _clean_base_url(url: str) -> str:
    value = url.strip().rstrip("/")
    if not value:
        raise ValueError("SUPABASE_URL is required")
    return value


def _json_object(value: Any, *, field_name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise TypeError(f"{field_name} must be a JSON object")


def runtime_config_from_row(row: dict[str, Any]) -> dict[str, Any]:
    scraper = row.get("scraper")
    name = row.get("name")
    source_type = row.get("source_type")
    sub_source_type = row.get("sub_source_type")
    item_type = row.get("item_type")

    required = {
        "scraper": scraper,
        "name": name,
        "source_type": source_type,
        "sub_source_type": sub_source_type,
        "item_type": item_type,
    }
    missing = [key for key, value in required.items() if value in (None, "")]
    if missing:
        raise ValueError(f"scraper config row is missing required fields: {', '.join(missing)}")

    input_value = _json_object(row.get("input"), field_name="input")
    input_value.pop("runtime", None)  # Older configs stored runtime settings alongside source input.
    return {
        "id": row.get("id"),
        "scraper": str(scraper),
        "name": str(name),
        "enabled": bool(row.get("enabled", True)),
        "priority": int(row.get("priority") or 100),
        "source_type": str(source_type),
        "sub_source_type": str(sub_source_type),
        "item_type": str(item_type),
        "input_schema_version": int(row.get("input_schema_version") or 1),
        "collection_schedule": row.get("collection_schedule"),
        "article_context": _json_object(row.get("article_context"), field_name="article_context"),
        "input": input_value,
    }


def split_supported_configs(
    configs: Iterable[dict[str, Any]],
    supported_types: Iterable[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    supported = set(supported_types)
    runnable: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for config in configs:
        if config["scraper"] in supported:
            runnable.append(config)
        else:
            skipped.append(config)

    return runnable, skipped


class SupabaseRestClient:
    def __init__(self, url: str, service_role_key: str) -> None:
        self.url = _clean_base_url(url)
        self.service_role_key = service_role_key.strip()
        if not self.service_role_key:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY is required")

    @classmethod
    def from_env(cls) -> "SupabaseRestClient":
        url = _clean_base_url(os.getenv("SUPABASE_URL", ""))
        if url != OCTOPUS_SUPABASE_URL:
            raise ValueError("SUPABASE_URL must point to the consolidated Octopus Supabase project")
        return cls(url, os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""))

    @property
    def headers(self) -> dict[str, str]:
        return {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }

    def _table_url(self, table_name: str) -> str:
        return f"{self.url}/rest/v1/{table_name}"

    SUPABASE_REST_RETRIES = 3
    SUPABASE_INSERT_RETRIES = 2

    def rpc(self, name: str, params: dict[str, Any]) -> Any:
        response = http_post(
            self._table_url(f"rpc/{name}"),
            headers=self.headers,
            json=params,
            timeout=120,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        return response.json()

    def read_x_windows(self, config_id: str) -> tuple[dict[str, Any], ...]:
        response = http_post(self._table_url("rpc/octp_x_local_read"), headers=self.headers,
                             json={"p_id": config_id}, timeout=12, retries=2)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise TypeError("Expected a list of X collection windows")
        return tuple(data)

    def fetch_enabled_config_rows(self) -> list[dict[str, Any]]:
        response = http_get(
            self._table_url(CONFIG_TABLE),
            headers=self.headers,
            params={
                "select": "*",
                "enabled": "eq.true",
                "archived_at": "is.null",
                "order": "priority.asc,name.asc",
            },
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise TypeError("Supabase config response must be a JSON array")
        return data

    def fetch_config_rows(self) -> list[dict[str, Any]]:
        response = http_get(
            self._table_url(CONFIG_TABLE),
            headers=self.headers,
            params={
                "select": "*",
                "order": "priority.asc,name.asc",
            },
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise TypeError("Supabase config response must be a JSON array")
        return data

    def update_scraper_config_input(
        self,
        config_id: str,
        *,
        input_value: dict[str, Any],
        input_schema_version: int,
    ) -> None:
        response = http_patch(
            self._table_url(CONFIG_TABLE),
            headers={**self.headers, "Prefer": "return=minimal"},
            params={"id": f"eq.{config_id}"},
            json={"input": input_value, "input_schema_version": input_schema_version},
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()

    def create_scrape_run(self, payload: dict[str, Any]) -> str | None:
        response = http_post(
            self._table_url(RUN_TABLE),
            headers={**self.headers, "Prefer": "return=representation"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_INSERT_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, list) and data:
            run_id = data[0].get("id")
            return str(run_id) if run_id else None
        return None

    def update_scrape_run(self, run_id: str, payload: dict[str, Any]) -> None:
        response = http_patch(
            self._table_url(RUN_TABLE),
            headers={**self.headers, "Prefer": "return=minimal"},
            params={"id": f"eq.{run_id}"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()

    def create_scrape_task(self, payload: dict[str, Any]) -> str | None:
        response = http_post(
            self._table_url(TASK_TABLE),
            headers={**self.headers, "Prefer": "return=representation"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_INSERT_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, list) and data:
            task_id = data[0].get("id")
            return str(task_id) if task_id else None
        return None

    def update_scrape_task(self, task_id: str, payload: dict[str, Any]) -> None:
        response = http_patch(
            self._table_url(TASK_TABLE),
            headers={**self.headers, "Prefer": "return=minimal"},
            params={"id": f"eq.{task_id}"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()

    def fetch_scraper_state(self, config_id: str) -> dict[str, Any]:
        response = http_get(
            self._table_url(STATE_TABLE),
            headers=self.headers,
            params={
                "select": "state",
                "scraper_config_id": f"eq.{config_id}",
                "limit": "1",
            },
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, list) and data:
            state = data[0].get("state")
            return state if isinstance(state, dict) else {}
        return {}

    def upsert_scraper_state(self, payload: dict[str, Any]) -> None:
        response = http_post(
            self._table_url(STATE_TABLE),
            headers={
                **self.headers,
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
            params={"on_conflict": "scraper_config_id"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()

    def create_scraper_log(self, payload: dict[str, Any]) -> str | None:
        response = http_post(
            self._table_url(LOG_TABLE),
            headers={**self.headers, "Prefer": "return=representation"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_INSERT_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, list) and data:
            log_id = data[0].get("id")
            return str(log_id) if log_id else None
        return None

    def update_scraper_log(self, log_id: str, payload: dict[str, Any]) -> None:
        response = http_patch(
            self._table_url(LOG_TABLE),
            headers={**self.headers, "Prefer": "return=minimal"},
            params={"id": f"eq.{log_id}"},
            json=payload,
            timeout=30,
            retries=self.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()


class SupabaseTable:
    """Generic PostgREST access for one table (processing layer)."""

    def __init__(self, client: SupabaseRestClient, name: str) -> None:
        self.client = client
        self.name = name

    @property
    def url(self) -> str:
        return self.client._table_url(self.name)

    def select(self, params: dict[str, str]) -> list[dict[str, Any]]:
        response = http_get(
            self.url,
            headers=self.client.headers,
            params={"select": "*", **params},
            timeout=30,
            retries=self.client.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise TypeError(f"Supabase {self.name} response must be a JSON array")
        return data

    def upsert(self, rows: list[dict[str, Any]], on_conflict: str) -> None:
        for start in range(0, len(rows), 200):
            response = http_post(
                self.url,
                headers={**self.client.headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
                params={"on_conflict": on_conflict},
                json=rows[start:start + 200],
                timeout=60,
                retries=self.client.SUPABASE_REST_RETRIES,
            )
            response.raise_for_status()

    def insert(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = http_post(
            self.url,
            headers={**self.client.headers, "Prefer": "return=representation"},
            json=payload,
            timeout=30,
            retries=self.client.SUPABASE_INSERT_RETRIES,
        )
        response.raise_for_status()
        data = response.json()
        return data[0] if isinstance(data, list) and data else {}

    def update(self, filters: dict[str, str], payload: dict[str, Any], *, require_match: bool = False) -> None:
        response = http_patch(
            self.url,
            headers={**self.client.headers, "Prefer": "return=representation" if require_match else "return=minimal"},
            params={**filters, "select": "id"} if require_match else filters,
            json=payload,
            timeout=30,
            retries=self.client.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()
        if require_match and not response.json():
            raise RuntimeError(f"No matching version in {self.name}")

    def delete(self, filters: dict[str, str]) -> None:
        if not filters:
            raise ValueError("refusing to delete without a filter")
        response = http_delete(
            self.url,
            headers={**self.client.headers, "Prefer": "return=minimal"},
            params=filters,
            timeout=30,
            retries=self.client.SUPABASE_REST_RETRIES,
        )
        response.raise_for_status()


def load_enabled_runtime_configs(client: SupabaseRestClient) -> list[dict[str, Any]]:
    return [runtime_config_from_row(row) for row in client.fetch_enabled_config_rows()]
