"""Managed adapter for product shutdown discovery across registries, media, and communities."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime

from crawler.core.contracts import (
    ChannelSpec,
    RawItem,
    RunContext,
    ScraperConfig,
    SourceAdapterBase,
    SourceRecord,
)
from crawler.core.registry import register_adapter
from crawler.sources.spec_helpers import (
    INTEGER,
    JSON_OBJECT,
    STRING,
    default_input,
    input_schema,
)

from . import CATALOG, TAG, ShutdownError, site_name

WALL_SECONDS = 35


def isolated(job: dict) -> dict:
    # Send only one public endpoint and parser ID. No Supabase, CI, OSS, or LLM secrets cross.
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "LANG",
            "TZ",
            "SSL_CERT_FILE",
            "SYSTEMROOT",
            "REQUESTS_CA_BUNDLE",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "no_proxy",
            "all_proxy",
        )
        if k in os.environ
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        child = subprocess.run(
            [sys.executable, "-m", "crawler.sources.shutdowns.worker"],
            env=env,
            input=json.dumps(job),
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=WALL_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ShutdownError(
            "wall_timeout", "discover", "单站已强制终止，检查请求或解析耗时", budget_seconds=WALL_SECONDS
        ) from None
    if child.returncode:
        raise ShutdownError(
            "worker_exit", "discover", "独立进程异常退出，检查资源限制或导入", exit_code=child.returncode
        )
    try:
        result = json.loads(child.stdout)
        if "error" in result:
            raise ShutdownError(**result["error"])
        if not isinstance(result["rows"], list) or not isinstance(result["info"], dict):
            raise TypeError
        return result
    except (ValueError, TypeError, KeyError):
        raise ShutdownError("invalid_result", "discover", "核对站点进程返回的数据结构") from None


@register_adapter
class ShutdownsAdapter(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="shutdowns",
        label="产品关闭",
        group="Monitor",
        default_source_type="shutdown",
        default_item_type="article",
        input_schema_version=1,
        input_schema=input_schema(
            source={
                "news_url": STRING,
                "source_tag": STRING,
                "metadata": JSON_OBJECT,
            },
            fetch={"limit": INTEGER},
        ),
        default_input=default_input(source={"news_url": "", "source_tag": TAG}, fetch={"limit": 60}),
        required_secrets=[],
        supported_enrichers=[],
        description="按 shutdowns_ 来源独立采集今日正式关停与新宣布停服的产品线索",
    )

    def discover(self, ctx: RunContext, config: ScraperConfig) -> list[SourceRecord]:
        src = config.input.source
        meta = src.get("metadata") or {}
        site = site_name(config.sub_source_type)
        if meta.get("catalog_id", CATALOG[site]) != CATALOG[site] or src.get("source_tag") != TAG:
            raise ShutdownError("config_mismatch", "validate_config", "核对产品关闭标签、来源编号与站点名")
        limit = max(1, min(int(config.input.fetch.get("limit", 60)), 150))
        result = isolated(
            {"site": site, "url": src.get("news_url", ""), "snapshot": ctx.snapshot_date, "limit": limit}
        )
        ctx.diagnostics.update(result["info"])
        extra = {
            **meta,
            "source_tag": TAG,
            "catalog_id": CATALOG[site],
            "tags": list(dict.fromkeys([TAG, *(meta.get("tags") or [])])),
        }
        return [
            SourceRecord(
                identity=r["url"],
                url=r["url"],
                title=r["title"],
                content=r["content"],
                source_published_date=datetime.fromisoformat(r["published"]) if r["published"] else None,
                extra=dict(extra),
                context_content={"shutdown": r["shutdown"]},
            )
            for r in result["rows"]
        ]

    def normalize(self, ctx: RunContext, record: SourceRecord, config: ScraperConfig) -> RawItem:
        return RawItem(
            title=record.title,
            original_url=record.url,
            source_name=config.name,
            source_type=config.source_type,
            item_type=config.item_type,
            identity=record.identity,
            author=record.author_id,
            author_url=record.author_url,
            body_text=record.content,
            raw_metrics=record.metrics,
            extra=record.extra,
            published_at=record.source_published_date,
            snapshot_date=ctx.snapshot_date,
            scraper_slug=config.sub_source_type,
            context_content=record.context_content,
        )
