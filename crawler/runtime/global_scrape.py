from __future__ import annotations

import argparse
from collections import Counter
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv() -> None:
        return None

from crawler.core.registry import list_types
from crawler.core.runner import run_config
from crawler.outputs import JsonlOutput, SupabaseOutput
from infra.feed_creators import configure_feed, fitness_profiles, record_checks
from infra.supabase import (
    SupabaseRestClient,
    runtime_config_from_row,
    split_supported_configs,
)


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


def _config_snapshot(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": config.get("id"),
        "name": config.get("name"),
        "scraper": config.get("scraper"),
        "enabled": config.get("enabled"),
        "priority": config.get("priority"),
        "source_type": config.get("source_type"),
        "sub_source_type": config.get("sub_source_type"),
        "item_type": config.get("item_type"),
        "input_schema_version": config.get("input_schema_version"),
        "input": config.get("input") or {},
    }


def _update_task_safe(client: SupabaseRestClient, task_id: str | None, payload: dict[str, Any]) -> None:
    if not task_id:
        return
    try:
        client.update_scrape_task(task_id, payload)
    except Exception as exc:
        print(f"  ⚠️ update scrape task failed: {exc}")


def _update_run_safe(client: SupabaseRestClient, run_id: str | None, payload: dict[str, Any]) -> None:
    if not run_id:
        return
    try:
        client.update_scrape_run(run_id, payload)
    except Exception as exc:
        print(f"  ⚠️ update scrape run failed: {exc}")


def run_global_scrape(args: argparse.Namespace) -> int:
    client = SupabaseRestClient.from_env()
    run_context = _github_run_context()
    only = getattr(args, "only", "") or ""
    include_disabled = bool(getattr(args, "include_disabled", False))
    if include_disabled and not only:
        raise ValueError("--include-disabled needs --only: it is for test runs of specific configs")
    schedule = getattr(args, "schedule", None)
    if schedule and (only or include_disabled):
        raise ValueError("A scheduled batch must run all enabled channels in its schedule")
    rows = client.fetch_config_rows() if include_disabled else client.fetch_enabled_config_rows()
    # Filter before decoding input so a malformed, unrelated site cannot stop
    # the daily workflow or a targeted replay. Decode legacy deal rows per task.
    wanted = {value.strip() for value in only.split(",") if value.strip()}
    loaded = []
    for row in rows:
        if row.get("archived_at") or (schedule and row.get("collection_schedule") != schedule):
            continue
        if only and row.get("sub_source_type") not in wanted:
            continue
        if row.get("scraper") in ("ai_blog", "deals") and str(row.get("sub_source_type", "")).startswith("deals_"):
            loaded.append({**row, "scraper": "deals"})
        else:
            loaded.append(runtime_config_from_row(row))
    configs, skipped = split_supported_configs(loaded, list_types())
    if schedule and (not configs or skipped):
        raise ValueError(f"Incomplete {schedule} collection configuration: {len(configs)} runnable, {len(skipped)} unsupported")
    if schedule:
        run_context.update(collection_schedule=schedule, write_supabase=bool(args.write_supabase),
                           channels=[c["sub_source_type"] for c in configs])
    if only and not configs:
        print(f"no enabled scraper config matches --only {sorted(wanted)}; nothing to do")
        return 0

    print(f"loaded enabled configs: runnable={len(configs)}, skipped={len(skipped)}")
    if skipped:
        skipped_names = ", ".join(f"{c['name']}({c['scraper']})" for c in skipped)
        print(f"skipped unsupported scraper configs: {skipped_names}")

    jsonl_output = JsonlOutput(Path(args.output)) if args.output else None
    if jsonl_output:
        jsonl_output.reset()
    supabase_output = SupabaseOutput(client) if args.write_supabase else None

    run_id = client.create_scrape_run(
        {
            "snapshot_date": args.date,
            "trigger_type": "github_action" if run_context.get("github_run_id") else "manual",
            "trigger_ref": run_context.get("github_run_url"),
            "status": "running",
            "summary": {**run_context, "skipped_unsupported": len(skipped)},
        }
    )

    total_items = 0
    total_written = 0
    failed = 0
    run_finalized = False

    try:
        for config in configs:
            print(f"running scraper: {config.get('name') or config['sub_source_type']} [{config['scraper']}]")
            started = time.monotonic()
            task_id = None
            roster = None
            checked_at = _utc_now_iso()
            try:
                roster = configure_feed(client, config)
                if roster == []:
                    print("No enabled feed accounts, keeping the previous cursor.")
                    continue
                task_id = client.create_scrape_task(
                    {
                        "run_id": run_id,
                        "scraper_config_id": config.get("id"),
                        "snapshot_date": args.date,
                        "scraper": config.get("scraper"),
                        "sub_source_type": config.get("sub_source_type"),
                        "status": "running",
                        "stage": "validate_config",
                        "config_snapshot": _config_snapshot(config),
                    }
                )
                if config["scraper"] == "deals":
                    config = runtime_config_from_row(config)
                state = client.fetch_scraper_state(str(config.get("id"))) if config.get("id") else {}
                if roster and config["scraper"] == "fitness_photos":
                    state["feed_profiles"] = fitness_profiles(roster)
                windows = ()
                if (os.getenv("OCTP_X_LOCAL", "1") != "0" and config.get("id")
                        and config["scraper"] in ("twitter_feed", "twitter_twscrape", "fitness_photos")):
                    # Local windows are the primary collection input for X and Instagram.
                    windows = client.read_x_windows(config["id"])
                result = run_config(
                    config,
                    args.date,
                    run_id=run_id,
                    task_id=task_id,
                    state=state,
                    local_windows=windows,
                    on_stage=lambda stage: _update_task_safe(client, task_id, {"stage": stage}),
                )

                _update_task_safe(
                    client,
                    task_id,
                    {
                        "stage": "sink",
                        "items_discovered": result.items_discovered,
                        "items_filtered": result.items_filtered,
                        "items_enriched": result.items_enriched,
                    },
                )

                written = 0
                if jsonl_output:
                    jsonl_output.write(result.rows)
                if supabase_output:
                    written = supabase_output.write(result.rows)

                duration_ms = int((time.monotonic() - started) * 1000)
                total_items += len(result.rows)
                total_written += written

                noop = bool(isinstance(result.state, dict) and result.state.pop("_noop", False))
                feed_errors = (result.state or {}).pop("feed_errors", {}) if isinstance(result.state, dict) else {}
                # State (e.g. the feed cursor) only advances when the rows reached
                # the durable sink; a JSONL-only test run or off-schedule no-op must not skip ahead.
                if noop:
                    print(f"  no newer local window for {config['name']}; keeping previous cursor and status")
                elif config.get("id") and not args.write_supabase:
                    print(f"  state not saved for {config['name']}: run without --write-supabase")
                elif config.get("id"):
                    client.upsert_scraper_state(
                        {
                            "scraper_config_id": config.get("id"),
                            "state": result.state or {},
                            "last_success_snapshot_date": args.date,
                            "last_success_run_id": run_id,
                        }
                    )

                if roster and args.write_supabase and not noop:
                    authors = Counter((row.get("author_id") or "").lower() for row in result.rows)
                    counts = authors
                    errors_by_key = feed_errors
                    if config["scraper"] == "twitter_feed":
                        counts = {r["creator_key"]: authors[r["account"].lower()] for r in roster}
                        errors_by_key = {
                            r["creator_key"]: feed_errors[r["account"].lower()]
                            for r in roster
                            if r["account"].lower() in feed_errors
                        }
                    record_checks(client, roster, checked_at, errors_by_key, counts)
                _update_task_safe(
                    client,
                    task_id,
                    {
                        "status": "success",
                        "stage": "done",
                        "items_written": written,
                        "duration_ms": duration_ms,
                        "error_message": None,
                        "error_logs": [],
                    },
                )
                print(
                    f"scraper complete: {config['name']} items={len(result.rows)} "
                    f"written={written} duration_ms={duration_ms}"
                )
            except Exception as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                failed += 1
                if roster and args.write_supabase:
                    record_checks(client, roster, checked_at, {
                        r["creator_key"]: f"Batch failed ({type(exc).__name__})" for r in roster
                    }, {})
                error = {"type": exc.__class__.__name__, "message": str(exc)}
                if config["scraper"] == "deals":
                    from crawler.sources.deals import failure

                    error = failure(exc, "task")
                    error["sub_source_type"] = config["sub_source_type"]
                    error["message"] = f"{error['code']} [{error['stage']}] {error['hint']}"
                print(f"scraper failed: {config.get('name') or config['sub_source_type']} [{config['scraper']}] {error['message']}")
                _update_task_safe(
                    client,
                    task_id,
                    {
                        "status": "failed",
                        "duration_ms": duration_ms,
                        "error_message": error["message"],
                        "error_logs": [error],
                    },
                )
                if args.fail_fast or (not args.continue_on_error and config["scraper"] != "deals"):
                    _update_run_safe(
                        client,
                        run_id,
                        {
                            "status": "failed",
                            "finished_at": _utc_now_iso(),
                            "summary": {
                                **run_context,
                                "configs": len(configs),
                                "skipped": len(skipped),
                                "failed": failed,
                                "items": total_items,
                                "written": total_written,
                            },
                        },
                    )
                    run_finalized = True
                    raise

        status = "success" if failed == 0 else ("failed" if failed == len(configs) else "partial")
        summary = {
            **run_context,
            "configs": len(configs),
            "skipped": len(skipped),
            "failed": failed,
            "items": total_items,
            "written": total_written,
            "write_supabase": bool(args.write_supabase),
            "output_path": str(args.output) if args.output else None,
        }
        completion = {"status": status, "finished_at": _utc_now_iso(), "summary": summary}
        if schedule and args.write_supabase:
            if not run_id:
                raise RuntimeError("The scheduled collection has no durable run identity")
            client.update_scrape_run(run_id, completion)
        else:
            _update_run_safe(client, run_id, completion)
        run_finalized = True
    except BaseException as exc:
        if not run_finalized:
            _update_run_safe(
                client,
                run_id,
                {
                    "status": "failed",
                    "finished_at": _utc_now_iso(),
                    "summary": {
                        **run_context,
                        "configs": len(configs),
                        "skipped": len(skipped),
                        "failed": failed,
                        "items": total_items,
                        "written": total_written,
                        "uncaught_error": f"{exc.__class__.__name__}: {exc}",
                    },
                },
            )
        raise

    print(
        "global scrape summary: "
        f"configs={len(configs)} skipped={len(skipped)} failed={failed} "
        f"items={total_items} written={total_written}"
    )
    return 1 if failed and args.fail_on_error else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run all enabled Octopus scraper configs")
    parser.add_argument("--date", default=date.today().isoformat(), help="Snapshot date, e.g. 2026-06-07")
    parser.add_argument(
        "--output",
        default="outputs/global_scrape/raw_items.jsonl",
        help="Optional JSONL output path for fetched raw_items rows.",
    )
    parser.add_argument(
        "--only",
        default="",
        help="Comma-separated sub_source_type values: run only these enabled configs (e.g. x_feed_accounts).",
    )
    parser.add_argument(
        "--include-disabled",
        action="store_true",
        help="With --only: also run those configs when disabled (manual test runs).",
    )
    parser.add_argument("--schedule", choices=("daily",), help="Run the complete set of channels on this schedule.")
    parser.add_argument("--write-supabase", action="store_true", help="Write crawler output to Supabase.")
    parser.add_argument("--continue-on-error", action="store_true", help="Continue after scraper failure.")
    parser.add_argument("--fail-on-error", action="store_true", help="Exit non-zero after all configs finish if failed.")
    parser.add_argument("--fail-fast", action="store_true", help="Stop immediately on first scraper failure.")
    return parser


def main() -> None:
    load_dotenv()
    raise SystemExit(run_global_scrape(build_parser().parse_args()))


if __name__ == "__main__":
    main()
