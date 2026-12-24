from __future__ import annotations

from typing import Any, Callable

from .contracts import RunContext, ScrapeTaskResult, ScraperConfig
from .registry import get_adapter, list_types
from .validation import validate_config, validate_raw_item


def run_config(
    config_row: dict[str, Any],
    snapshot_date: str,
    *,
    run_id: str | None = None,
    task_id: str | None = None,
    state: dict[str, Any] | None = None,
    local_windows: tuple[dict[str, Any], ...] = (),
    on_stage: Callable[[str], None] | None = None,
) -> ScrapeTaskResult:
    config = ScraperConfig.from_mapping(config_row)
    # Legacy source rows keep their IDs, enabled flags and editable admin schema.
    is_deal = config.scraper == "deals" or (
        config.scraper == "ai_blog" and config.sub_source_type.startswith("deals_")
    )
    adapter_cls = get_adapter("deals" if is_deal else config.scraper)
    if adapter_cls is None:
        raise ValueError(f"unknown scraper type: {config.scraper}; available={list_types()}")
    validate_config(adapter_cls.spec, config)

    adapter = adapter_cls()
    ctx = RunContext(snapshot_date=snapshot_date, run_id=run_id, task_id=task_id,
                     state=state or {}, local_windows=local_windows)
    if on_stage:
        on_stage("discover")
    records = adapter.discover(ctx, config)
    if on_stage:
        on_stage("prune")
    pruned = adapter.prune(ctx, records, config)
    if on_stage:
        on_stage("enrich")
    enriched = adapter.enrich(ctx, pruned, config)

    if on_stage:
        on_stage("normalize")
    items = []
    for record in enriched:
        item = adapter.normalize(ctx, record, config)
        item.snapshot_date = snapshot_date
        item.scraper_slug = config.sub_source_type
        item.source_type = config.source_type
        item.item_type = config.item_type
        item.scraper_config_snapshot = {
            "id": config.id,
            "name": config.name,
            "scraper": config.scraper,
            "priority": config.priority,
            "source_type": config.source_type,
            "sub_source_type": config.sub_source_type,
            "item_type": config.item_type,
            "input_schema_version": config.input_schema_version,
            "input": config.input.to_dict(),
        }
        items.append(item)

    if items and not is_deal and config.scraper != "shutdowns" and config_row.get("article_context"):
        from concurrent.futures import ThreadPoolExecutor
        from functools import partial
        from crawler.sources.article_context import collect_article_context

        collect = partial(collect_article_context, snapshot_date=snapshot_date, options=config_row["article_context"])
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(collect, items))

    if on_stage:
        on_stage("validate_output")
    rows: list[dict[str, Any]] = []
    for item in items:
        validate_raw_item(item)
        rows.append(item.to_output_dict())

    return ScrapeTaskResult(
        rows=rows,
        items_discovered=len(records),
        items_filtered=len(pruned),
        items_enriched=len(enriched),
        state=ctx.state,
        diagnostics=ctx.diagnostics,
    )


def run_scrapers(configs: list[dict[str, Any]], snapshot_date: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for config in configs:
        if config.get("enabled") is False:
            continue
        rows.extend(run_config(config, snapshot_date).rows)
    return rows
