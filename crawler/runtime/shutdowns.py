"""Independent collection for product shutdown sources (产品关闭), isolated from deals & daily."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crawler.core.registry import get_adapter
from crawler.core.runner import run_config
from crawler.sources.shutdowns import (
    CATALOG,
    ShutdownError,
    default_config_rows,
    failure,
    module_name,
    site_name,
)
from crawler.sources.shutdowns.page import CN


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _github_run_context() -> dict[str, Any]:
    server_url = os.getenv("GITHUB_SERVER_URL", "https://github.com")
    repository = os.getenv("GITHUB_REPOSITORY", "")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    run_attempt = os.getenv("GITHUB_RUN_ATTEMPT", "")
    run_url = f"{server_url}/{repository}/actions/runs/{run_id}" if repository and run_id else ""
    return {
        "github_run_id": run_id or None,
        "github_run_attempt": run_attempt or None,
        "github_run_url": run_url or None,
        "github_workflow": os.getenv("GITHUB_WORKFLOW") or None,
        "github_ref": os.getenv("GITHUB_REF") or None,
        "github_sha": os.getenv("GITHUB_SHA") or None,
        "github_actor": os.getenv("GITHUB_ACTOR") or None,
    }


def _runtime_config(row: dict[str, Any]) -> dict[str, Any]:
    raw_input = row.get("input") or {}
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    input_value = dict(raw_input)
    input_value.pop("runtime", None)
    return {
        "id": row.get("id"),
        "scraper": str(row.get("scraper") or "shutdowns"),
        "name": str(row.get("name") or row.get("sub_source_type") or ""),
        "enabled": bool(row.get("enabled", True)),
        "priority": int(row.get("priority") or 100),
        "source_type": str(row.get("source_type") or "SHUTDOWN"),
        "sub_source_type": str(row.get("sub_source_type") or ""),
        "item_type": str(row.get("item_type") or "article"),
        "input_schema_version": int(row.get("input_schema_version") or 1),
        "input": input_value,
    }


def select_rows(rows: list[dict[str, Any]], only: str = "") -> list[dict[str, Any]]:
    wanted = {part.strip() for part in only.split(",") if part.strip()}
    if only and not wanted:
        raise ValueError("Empty --only selection")
    selected = [
        row
        for row in rows
        if row.get("enabled")
        and not row.get("archived_at")
        and str(row.get("sub_source_type", "")).startswith("shutdowns_")
        and (not wanted or row["sub_source_type"] in wanted)
    ]
    missing = wanted.difference(row["sub_source_type"] for row in selected)
    if missing:
        raise ValueError(f"Unknown or disabled shutdown sources: {sorted(missing)}")
    return selected


def _write_supabase_rows(client: Any, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    if hasattr(client, "write_observations"):
        return int(client.write_observations(rows))
    from crawler.outputs import SupabaseOutput

    return SupabaseOutput(client).write(rows)


def collect_one(
    row: dict[str, Any],
    snapshot: str,
    *,
    client: Any = None,
    run_id: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """No shared site state. Catch failures including task creation and persistence."""
    started = time.monotonic()
    sub = row["sub_source_type"]
    task_id = None
    report: dict[str, Any] = dict(sub_source_type=sub, snapshot_date=snapshot, items=0, written=0)
    collected_rows: list[dict[str, Any]] = []
    stage = "create_task"
    try:
        if client:
            task_id = client.create_scrape_task(
                {
                    "run_id": run_id,
                    "scraper_config_id": row.get("id"),
                    "snapshot_date": snapshot,
                    "scraper": "shutdowns",
                    "sub_source_type": sub,
                    "status": "running",
                    "config_snapshot": {
                        "id": row.get("id"),
                        "name": row.get("name"),
                        "sub_source_type": sub,
                        "scraper": "shutdowns",
                    },
                    "stage": "validate_config",
                }
            )
            if not task_id:
                raise RuntimeError("Missing task ID")
            report["task_id"] = task_id
        stage = "validate_config"
        slug = site_name(sub)
        report.update(
            parser=slug,
            catalog_id=CATALOG[slug],
            module=f"crawler/sources/shutdowns/sites/{module_name(slug)}.py",
        )
        config = _runtime_config(row)
        if config["scraper"] != "shutdowns":
            raise ShutdownError("wrong_adapter", stage, "仅允许已登记的产品关闭来源")

        def on_stage(current: str) -> None:
            nonlocal stage
            stage = current

        result = run_config(config, snapshot, run_id=run_id, task_id=task_id, on_stage=on_stage)
        collected_rows = result.rows
        report.update(result.diagnostics, items=len(result.rows))
        stage = "sink"
        if client:
            report["written"] = _write_supabase_rows(client, result.rows)
        report["status"] = "success"
    except Exception as exc:
        report.update(failure(exc, stage), status="failed")
    report["duration_ms"] = int((time.monotonic() - started) * 1000)
    if task_id:
        failed = report["status"] == "failed"
        try:
            client.update_scrape_task(
                task_id,
                {
                    "status": report["status"],
                    "stage": stage if failed else "done",
                    "items_discovered": report["items"],
                    "items_filtered": report["items"],
                    "items_enriched": report["items"],
                    "items_written": report["written"],
                    "duration_ms": report["duration_ms"],
                    "error_message": f"{report['code']} [{report['stage']}] {report['hint']}"
                    if failed
                    else None,
                    "error_logs": [report.copy()] if failed else [],
                },
            )
        except Exception as exc:
            report["task_update_error"] = failure(exc, "update_task")
            if not failed:
                report.update(report["task_update_error"], status="failed")
    return report, collected_rows


def collect(
    rows: list[dict[str, Any]],
    snapshot: str,
    output: Path,
    *,
    items_output: Path | None = None,
    client: Any = None,
    workers: int = 4,
) -> dict[str, Any]:
    if not rows:
        raise ValueError("No enabled shutdown sources selected")
    get_adapter("shutdowns")
    output.parent.mkdir(parents=True, exist_ok=True)
    if items_output:
        items_output.parent.mkdir(parents=True, exist_ok=True)
    context = {
        **_github_run_context(),
        "collection_schedule": "shutdowns",
        "write_supabase": client is not None,
        "channels": [r["sub_source_type"] for r in rows],
    }
    run_id = None
    if client:
        run_id = client.create_scrape_run(
            {
                "snapshot_date": snapshot,
                "trigger_type": "github_action" if context["github_run_id"] else "manual",
                "trigger_ref": context["github_run_url"],
                "status": "running",
                "summary": context,
            }
        )
        if not run_id:
            raise RuntimeError("Missing shutdowns collection ID")
    reports: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    try:
        with output.open("w", encoding="utf-8") as log, ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = {
                pool.submit(collect_one, row, snapshot, client=client, run_id=run_id): row["sub_source_type"]
                for row in rows
            }
            for future in as_completed(tasks):
                try:
                    report, site_items = future.result()
                except Exception as exc:
                    report = dict(
                        sub_source_type=tasks[future],
                        status="failed",
                        items=0,
                        written=0,
                        **failure(exc, "task"),
                    )
                    site_items = []
                reports.append(report)
                all_items.extend(site_items)
                line = json.dumps(report, ensure_ascii=False)
                print(line, flush=True)
                print(line, file=log, flush=True)
        if items_output:
            with items_output.open("w", encoding="utf-8") as out_items:
                for item in all_items:
                    out_items.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
        failed = sum(r["status"] == "failed" for r in reports)
        status = "failed" if failed == len(rows) else "partial" if failed else "success"
        summary = dict(
            context,
            configs=len(rows),
            failed=failed,
            items=sum(r["items"] for r in reports),
            written=sum(r["written"] for r in reports),
            sites=reports,
        )
    except BaseException:
        if client:
            client.update_scrape_run(
                run_id,
                {"status": "failed", "finished_at": _utc_now_iso(), "summary": dict(context, sites=reports)},
            )
        raise
    if client:
        client.update_scrape_run(
            run_id, {"status": status, "finished_at": _utc_now_iso(), "summary": summary}
        )
    return summary


def resolve_config_rows(only: str, *, client: Any = None) -> list[dict[str, Any]]:
    """Prefer managed Supabase octp_scraper_configs rows when present; fall back to defaults."""
    if client is not None:
        db_rows = client.fetch_enabled_config_rows()
        managed = [
            r
            for r in db_rows
            if not r.get("archived_at") and str(r.get("sub_source_type", "")).startswith("shutdowns_")
        ]
        if managed:
            return select_rows(managed, only)
    return select_rows(default_config_rows(), only)


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect product shutdown sources. Default is read-only.")
    parser.add_argument("--only", default="", help="Exact shutdowns_ names separated by commas")
    parser.add_argument("--date", default="", help="Beijing snapshot date YYYY-MM-DD")
    parser.add_argument("--write-supabase", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("outputs/shutdowns/diagnostics.jsonl"))
    parser.add_argument("--items-output", type=Path, default=Path("outputs/shutdowns/raw_items.jsonl"))
    args = parser.parse_args()

    client = None
    if args.write_supabase or (os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY")):
        from infra.supabase import SupabaseRestClient

        client = SupabaseRestClient.from_env()

    rows = resolve_config_rows(args.only, client=client)
    today = args.date or datetime.now(CN).date().isoformat()
    summary = collect(
        rows,
        today,
        args.output,
        items_output=args.items_output,
        client=client if args.write_supabase else None,
    )
    print("configs={configs} failed={failed} items={items} written={written}".format(**summary))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(
                f"### 产品关闭采集 · {today}\n\n|来源|结果|HTTP|候选|写入|耗时 ms|\n|---|---|---|---|---|---|",
                file=out,
            )
            for r in sorted(summary["sites"], key=lambda v: v["sub_source_type"]):
                sub = re.sub(r"[^a-z0-9_]", "_", r["sub_source_type"])[:70]
                print(
                    f"|{sub}|{r.get('code', r.get('result', r['status']))}|{r.get('http_status', '')}|"
                    f"{r['items']}|{r['written']}|{r.get('duration_ms', '')}|",
                    file=out,
                )
    if summary["failed"]:
        print(f"::warning::{summary['failed']} shutdown sources failed. See diagnostics.jsonl for each task.")
    raise SystemExit(int(summary["failed"] == len(rows)))
