"""Collect reusable article text, media references and related search results."""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

from crawler.core.contracts import RawItem
from infra.gateways.http_transport import http_post
from infra.gateways.jina_reader import fetch_jina_text
from infra.gateways.link_checker import is_accessible
from infra.gateways.oss import upload_image_to_oss

_IMAGE = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_VIDEO = (".mp4", ".webm", ".mov")


def collect_article_context(item: RawItem, snapshot_date: str, options: dict) -> None:
    context = item.context_content
    host = (urlsplit(item.original_url).hostname or "").lower()
    skip = options.get("skip_domains", [])
    if options.get("check_links"):
        item.extra["link_accessible"] = is_accessible(item.original_url)
    has_body = any(context.get(k) for k in ("original_content", "readme", "full_text_fetched"))
    if (
        options.get("full_text")
        and not has_body
        and host
        and not any(host == d or host.endswith("." + d) for d in skip)
    ):
        try:
            body = fetch_jina_text(item.original_url, timeout=15, max_retries=1)
            if body.strip():
                context["original_content"] = body[:12000]
        except Exception as exc:
            print(f"Full text unavailable for {host}: {type(exc).__name__}")

    if options.get("archive_images"):
        urls = [
            u
            for u in item.extra.get("media_urls", [])
            if isinstance(u, str) and u.startswith(("http://", "https://"))
        ]
        for _, url in re.findall(
            r"!\[([^\]]*)\]\(([^)]+)\)", context.get("original_content") or item.body_text or ""
        ):
            path = urlsplit(url).path.lower()
            if (
                not url.startswith(("http://", "https://"))
                or "avatar" in url.lower()
                or "logo" in url.lower()
            ):
                continue
            if item.extra.get("readme_images") and path.endswith(_IMAGE):
                continue
            if path.endswith(_IMAGE + _VIDEO):
                urls.append(url)
        if urls:
            day = snapshot_date.replace("-", "")
            item.extra["media_urls"] = [
                url if urlsplit(url).path.lower().endswith(_VIDEO) else upload_image_to_oss(url, day) or url
                for url in dict.fromkeys(urls)
            ]

    if not options.get("web_search"):
        return
    key = os.getenv("TAVILY_API_KEY")
    if not key:
        print("Related search skipped: TAVILY_API_KEY is unavailable")
        return
    query = item.title
    paper_id = item.extra.get("arxiv_id") or item.extra.get("paper_id")
    if paper_id:
        query += f" arxiv {paper_id}"
    try:
        response = http_post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}"},
            json={"query": query, "max_results": 5, "search_depth": "basic"},
            timeout=15,
        )
        response.raise_for_status()
        context["web_search"] = {
            "query": query,
            "results": [
                {
                    "title": r.get("title", ""),
                    "url": r.get("url", ""),
                    "content": (r.get("content") or "")[:600],
                }
                for r in response.json().get("results", [])[:5]
            ],
        }
    except Exception as exc:
        print(f"Related search unavailable for {item.title}: {type(exc).__name__}")
