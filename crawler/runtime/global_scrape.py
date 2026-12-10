from __future__ import annotations

import argparse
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
from infra.supabase import (
    SupabaseRestClient,
    load_enabled_runtime_configs,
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
    if include_disabled:
        loaded = [
            runtime_config_from_row(row)
            for row in client.fetch_config_rows()
            if not row.get("archived_at")
        ]
    else:
        loaded = load_enabled_runtime_configs(client)
    schedule = getattr(args, "schedule", None)
    if schedule:
        if only or include_disabled:
            raise ValueError("A scheduled batch must run all enabled channels in its schedule")
        loaded = [c for c in loaded if c.get("collection_schedule") == schedule]
    elif not only:
        # A general all-source scrape must not spend a weekly channel's inventory.
        loaded = [c for c in loaded if c.get("collection_schedule") != "weekly"]
    configs, skipped = split_supported_configs(loaded, list_types())
    if schedule and (not configs or skipped):
        raise ValueError(f"Incomplete {schedule} collection configuration: {len(configs)} runnable, {len(skipped)} unsupported")
    if schedule:
        run_context.update(collection_schedule=schedule, write_supabase=bool(args.write_supabase),
                           channels=[c["sub_source_type"] for c in configs])
    if only:
        wanted = {value.strip() for value in only.split(",") if value.strip()}
        configs = [c for c in configs if c.get("sub_source_type") in wanted]
        skipped = [c for c in skipped if c.get("sub_source_type") in wanted]
        if not configs:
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
            print(f"running scraper: {config['name']} [{config['scraper']}]")
            started = time.monotonic()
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

            try:
                state = client.fetch_scraper_state(str(config.get("id"))) if config.get("id") else {}
                weekly = config.get("collection_schedule") == "weekly"
                photo_channel = config["scraper"] == "reviewed_photos"
                if photo_channel and not weekly:
                    raise ValueError("Reviewed photo inventory requires a weekly schedule")
                if weekly:
                    window = client.rpc("octp_weekly_status", {"p_channel": config["id"], "p_date": args.date})
                    if window["sealed"] and args.write_supabase:
                        _update_task_safe(client, task_id, {"status": "skipped", "stage": "done",
                                                           "items_written": 0, "duration_ms": int((time.monotonic() - started) * 1000)})
                        continue
                    if photo_channel:
                        state = {**state, "known_sources": window["known_sources"],
                                 "archive_photos": bool(args.write_supabase)}
                result = run_config(
                    config,
                    args.date,
                    run_id=run_id,
                    task_id=task_id,
                    state=state,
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
                    if weekly:
                        written = supabase_output.write_weekly(config["id"], args.date, result.rows)
                    else:
                        written = supabase_output.write(result.rows)

                duration_ms = int((time.monotonic() - started) * 1000)
                total_items += len(result.rows)
                total_written += written

                # State (e.g. the feed cursor) only advances when the rows reached
                # the durable sink; a JSONL-only test run must not skip ahead.
                if config.get("id") and not args.write_supabase:
                    print(f"  state not saved for {config['name']}: run without --write-supabase")
                elif config.get("id") and not photo_channel and (not weekly or written > 0):
                    client.upsert_scraper_state(
                        {
                            "scraper_config_id": config.get("id"),
                            "state": result.state or {},
                            "last_success_snapshot_date": args.date,
                            "last_success_run_id": run_id,
                        }
                    )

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
                print(f"scraper failed: {config['name']} [{config['scraper']}] {exc}")
                _update_task_safe(
                    client,
                    task_id,
                    {
                        "status": "failed",
                        "duration_ms": duration_ms,
                        "error_message": str(exc),
                        "error_logs": [{"type": exc.__class__.__name__, "message": str(exc)}],
                    },
                )
                if args.fail_fast or not args.continue_on_error:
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
    parser.add_argument("--schedule", choices=("daily", "weekly"), help="Run the complete set of channels on this schedule.")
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
