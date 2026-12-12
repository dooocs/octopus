"""Managed deal adapter, including existing ai_blog rows tagged 优惠信息."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime

from crawler.core.contracts import RunContext, ScraperConfig, SourceRecord
from crawler.core.registry import register_adapter
from crawler.sources.ai_blog import AIBlogAdapter
from crawler.sources.spec_helpers import (
    INTEGER,
    JSON_OBJECT,
    STRING,
    default_input,
    input_schema,
)

from . import CATALOG, TAG, DealError, site_name

WALL_SECONDS = 35


def isolated(job: dict) -> dict:
    # Send only one public endpoint and the parser ID. No Supabase, CI, OSS,
    # model credentials or shared cookies go to the site process.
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
            [sys.executable, "-m", "crawler.sources.deals.worker"],
            env=env,
            input=json.dumps(job),
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=WALL_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise DealError(
            "wall_timeout", "discover", "单站已强制终止，检查请求或解析耗时", budget_seconds=WALL_SECONDS
        ) from None
    if child.returncode:
        raise DealError(
            "worker_exit", "discover", "独立进程异常退出，检查资源限制或导入", exit_code=child.returncode
        )
    try:
        result = json.loads(child.stdout)
        if "error" in result:
            raise DealError(**result["error"])
        if not isinstance(result["rows"], list) or not isinstance(result["info"], dict):
            raise TypeError
        return result
    except (ValueError, TypeError, KeyError):
        raise DealError("invalid_result", "discover", "核对站点进程返回的数据结构") from None


@register_adapter
class DealsAdapter(AIBlogAdapter):
    spec = replace(
        AIBlogAdapter.spec,
        scraper="deals",
        label="优惠信息",
        description="按 deals_ 来源独立采集公开优惠候选",
        input_schema=input_schema(
            source={
                "news_url": STRING,
                "base_url": STRING,
                "metadata": JSON_OBJECT,
                "source_tag": STRING,
                "link_selector": STRING,
                "author": STRING,
            },
            fetch={**AIBlogAdapter.spec.input_schema["properties"]["fetch"]["properties"], "limit": INTEGER},
        ),
        default_input=default_input(source={"news_url": "", "source_tag": TAG}, fetch={"limit": 50}),
        supported_enrichers=[],
    )

    def discover(self, ctx: RunContext, config: ScraperConfig) -> list[SourceRecord]:
        src = config.input.source
        meta = src.get("metadata") or {}
        site = site_name(config.sub_source_type)
        if meta.get("catalog_id", CATALOG[site]) != CATALOG[site] or src.get("source_tag") != TAG:
            raise DealError("config_mismatch", "validate_config", "核对优惠信息标签、来源编号与站点名")
        limit = max(1, min(config.input.fetch.get("limit", 50), 150))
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
                context_content={"deal": r["deal"]},
            )
            for r in result["rows"]
        ]

    def enrich(self, ctx, records, config):
        # No unbounded detail fetches, paid providers or model-based verification.
        return records
