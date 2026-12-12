"""Independent collection for the sites tagged 优惠信息, outside the daily receipt."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from crawler.core.registry import get_adapter
from crawler.core.runner import run_config
from crawler.outputs import SupabaseOutput
from crawler.runtime.global_scrape import _github_run_context, _utc_now_iso
from crawler.sources.deals import CATALOG, DealError, failure, module_name, site_name
from crawler.sources.deals.page import CN
from infra.supabase import SupabaseRestClient, runtime_config_from_row


def select_rows(rows, only=""):
    wanted = {part.strip() for part in only.split(",") if part.strip()}
    if only and not wanted:
        raise ValueError("Empty --only selection")
    selected = [
        row
        for row in rows
        if row.get("enabled")
        and not row.get("archived_at")
        and str(row.get("sub_source_type", "")).startswith("deals_")
        and (not wanted or row["sub_source_type"] in wanted)
    ]
    missing = wanted.difference(row["sub_source_type"] for row in selected)
    if missing:
        raise ValueError(f"Unknown or disabled sources: {sorted(missing)}")
    return selected


def collect_one(row, snapshot, *, client=None, run_id=None):
    """No shared site state. Catch failures including task creation and persistence."""
    started = time.monotonic()
    sub = row["sub_source_type"]
    task_id = None
    report = dict(sub_source_type=sub, snapshot_date=snapshot, items=0, written=0)
    stage = "create_task"
    try:
        if client:
            task_id = client.create_scrape_task(
                {
                    "run_id": run_id,
                    "scraper_config_id": row.get("id"),
                    "snapshot_date": snapshot,
                    "scraper": "deals",
                    "sub_source_type": sub,
                    "status": "running",
                    "config_snapshot": {
                        "id": row.get("id"),
                        "name": row.get("name"),
                        "sub_source_type": sub,
                        "scraper": "deals",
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
            module=f"crawler/sources/deals/sites/{module_name(slug)}.py",
        )
        config = runtime_config_from_row(row)
        if config["scraper"] not in ("ai_blog", "deals"):
            raise DealError("wrong_adapter", stage, "仅允许已登记的优惠来源")
        config["scraper"] = "deals"

        def on_stage(current):
            nonlocal stage
            stage = current

        result = run_config(config, snapshot, run_id=run_id, task_id=task_id, on_stage=on_stage)
        report.update(result.diagnostics, items=len(result.rows))
        stage = "sink"
        if client:
            report["written"] = SupabaseOutput(client).write(result.rows)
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
    return report


def collect(rows, snapshot, output: Path, *, client=None, workers=4):
    if not rows:
        raise ValueError("No enabled deals sources selected")
    get_adapter("deals")  # initialize the shared registry once, not concurrently
    output.parent.mkdir(parents=True, exist_ok=True)
    context = {
        **_github_run_context(),
        "collection_schedule": "deals",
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
            raise RuntimeError("Missing deals collection ID")
    reports = []
    try:
        with output.open("w", encoding="utf-8") as log, ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = {
                pool.submit(collect_one, row, snapshot, client=client, run_id=run_id): row["sub_source_type"]
                for row in rows
            }
            for future in as_completed(tasks):
                try:
                    report = future.result()
                except Exception as exc:
                    report = dict(
                        sub_source_type=tasks[future],
                        status="failed",
                        items=0,
                        written=0,
                        **failure(exc, "task"),
                    )
                reports.append(report)
                line = json.dumps(report, ensure_ascii=False)
                print(line, flush=True)
                print(line, file=log, flush=True)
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


def main():
    parser = argparse.ArgumentParser(description="Collect only enabled deal sources. Default is read-only.")
    parser.add_argument("--only", default="", help="Exact deals_ names separated by commas")
    parser.add_argument("--write-supabase", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("outputs/deals/diagnostics.jsonl"))
    args = parser.parse_args()
    client = SupabaseRestClient.from_env()
    rows = select_rows(client.fetch_enabled_config_rows(), args.only)
    today = datetime.now(CN).date().isoformat()
    summary = collect(rows, today, args.output, client=client if args.write_supabase else None)
    print("configs={configs} failed={failed} items={items} written={written}".format(**summary))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(
                f"### 优惠采集 · {today}\n\n|来源|结果|HTTP|候选|写入|耗时 ms|\n|---|---|---|---|---|---|",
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
        print(f"::warning::{summary['failed']} sources failed. See diagnostics.jsonl for each task.")
    raise SystemExit(int(summary["failed"] == len(rows)))
