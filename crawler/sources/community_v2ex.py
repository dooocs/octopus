from __future__ import annotations

import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from crawler.core.contracts import ChannelSpec, RawItem, RunContext, ScraperConfig, SourceAdapterBase, SourceRecord, enrich_enabled
from crawler.core.registry import register_adapter
from infra.gateways.http_transport import http_get

from .spec_helpers import INTEGER, STRING, default_input, input_schema

V2EX_HOT_API = "https://www.v2ex.com/api/topics/hot.json"
V2EX_REPLIES_API = "https://www.v2ex.com/api/replies/show.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_CLICKS_RE = re.compile(r"([\d,]+)\s*(?:次点击|views?|clicks?)", re.IGNORECASE)
_HEART_COUNT_RE = re.compile(r"(\d+)")


def _normalize_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def _clean_html(text: str) -> str:
    if not text:
        return ""
    if "<" not in text:
        return _normalize_text(text)

    soup = BeautifulSoup(text, "html.parser")
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for link in soup.find_all("a"):
        href = (link.get("href") or "").strip()
        label = link.get_text(" ", strip=True)
        if href.startswith(("http://", "https://")) and "v2ex.com/member/" not in href:
            if label and href not in label:
                link.replace_with(f"{label} ({href})")
            else:
                link.replace_with(href)
        else:
            link.replace_with(label)
    for li in soup.find_all("li"):
        li_text = li.get_text(" ", strip=True)
        if li_text:
            li.replace_with(f"\n- {li_text}\n")
    for block in soup.find_all(["p", "div", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "tr"]):
        block.insert_before("\n")
        block.insert_after("\n")

    return _normalize_text(soup.get_text())


def _extract_post_content(topic: dict) -> str:
    raw = topic.get("content")
    if isinstance(raw, str) and raw.strip():
        return _normalize_text(raw)
    return _clean_html(topic.get("content_rendered") or "")


def _parse_topic_page(html: str) -> dict:
    if not html:
        return {"clicks": 0, "post_content": "", "subtles": [], "reply_thanks": {}}

    clicks_match = _CLICKS_RE.search(html)
    clicks = int(clicks_match.group(1).replace(",", "")) if clicks_match else 0

    soup = BeautifulSoup(html, "html.parser")

    post_content = ""
    for tc in soup.select("div.topic_content"):
        if tc.find_parent(class_="subtle") is not None:
            continue
        candidate = _clean_html(str(tc))
        if candidate:
            post_content = candidate
            break

    subtles: list[str] = []
    for subtle in soup.select("div.subtle"):
        body_node = subtle.select_one("div.topic_content") or subtle
        cleaned = _clean_html(str(body_node))
        if cleaned:
            subtles.append(cleaned)

    reply_thanks: dict[int, int] = {}
    for cell in soup.select("div.cell[id^='r_']"):
        raw_id = cell.get("data-reply-id") or str(cell.get("id") or "")[2:]
        try:
            reply_id = int(str(raw_id))
        except (TypeError, ValueError):
            continue
        heart_img = cell.select_one("img[alt='❤️'], img[src*='heart']")
        count_text = ""
        if heart_img and heart_img.parent:
            count_text = heart_img.parent.get_text(" ", strip=True)
        else:
            for span in cell.select("span.small.fade"):
                text = span.get_text(" ", strip=True)
                if "♥" in text or "❤" in text:
                    count_text = text
                    break
        if count_text:
            num = _HEART_COUNT_RE.search(count_text)
            if num:
                reply_thanks[reply_id] = int(num.group(1))

    return {
        "clicks": clicks,
        "post_content": post_content,
        "subtles": subtles,
        "reply_thanks": reply_thanks,
    }


def _fetch_replies(topic_id: int, max_fetch: int) -> list[dict]:
    try:
        resp = http_get(V2EX_REPLIES_API, params={"topic_id": topic_id, "p": 1}, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return []
        replies = resp.json()
        return replies[:max_fetch] if isinstance(replies, list) else []
    except Exception:
        return []


def _top_replies(replies: list[dict], max_keep: int, html_thanks: dict[int, int] | None = None) -> list[dict]:
    thanks_map = html_thanks or {}
    enriched: list[tuple[int, int, dict]] = []
    for idx, reply in enumerate(replies):
        raw_id = reply.get("id")
        try:
            rid = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            rid = None
        api_thanked = int(reply.get("thanked") or 0)
        html_thanked = thanks_map.get(rid, 0) if rid is not None else 0
        thanked = max(api_thanked, html_thanked)
        enriched.append((thanked, idx, reply))

    enriched.sort(key=lambda entry: (-entry[0], entry[1]))

    top: list[dict] = []
    for thanked, _, reply in enriched[:max_keep]:
        author = reply.get("member", {}).get("username", "匿名")
        raw_text = reply.get("content")
        text = _normalize_text(raw_text) if isinstance(raw_text, str) and raw_text.strip() else _clean_html(reply.get("content_rendered") or "")
        if not text:
            continue
        top.append(
            {
                "id": reply.get("id"),
                "author": author,
                "text": text[:1200],
                "thanked": thanked,
                "created_at": datetime.fromtimestamp(reply.get("created", 0), tz=timezone.utc).isoformat()
                if reply.get("created")
                else None,
            }
        )
    return top


def _build_discussion(record: SourceRecord, top_replies: list[dict]) -> str:
    lines = []
    if record.context_content.get("post_content"):
        lines.append(f"【原帖】{record.context_content['post_content']}\n")
    subtles = record.context_content.get("subtles") or []
    for idx, subtle in enumerate(subtles, start=1):
        lines.append(f"【附言 {idx}】{subtle}\n")
    if top_replies:
        lines.append(f"【热门讨论】（共 {record.metrics.get('replies', 0)} 条回复，精选 {len(top_replies)} 条）\n")
        for reply in top_replies:
            thanked = reply.get("thanked", 0)
            prefix = f"👍{thanked} " if thanked else ""
            lines.append(f"{prefix}@{reply['author']}: {reply['text']}\n")
    return "\n".join(lines)


@register_adapter
class V2EXAdapter(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="community_v2ex",
        label="V2EX",
        group="Community",
        default_source_type="community",
        default_item_type="discussion",
        input_schema_version=1,
        input_schema=input_schema(
            source={"source_tag": STRING},
            fetch={
                "top_n": INTEGER,
                "top_clicked_limit": INTEGER,
                "max_replies_to_fetch": INTEGER,
                "max_replies_to_keep": INTEGER,
            },
            enrich_names=["top_replies"],
        ),
        default_input=default_input(
            fetch={"top_n": 10, "top_clicked_limit": 10, "max_replies_to_fetch": 30, "max_replies_to_keep": 10},
            enrich=[{"name": "top_replies", "when": "always"}],
        ),
        supported_enrichers=["top_replies"],
        description="抓取 V2EX 热门技术讨论。",
    )

    def discover(self, ctx: RunContext, config: ScraperConfig) -> list[SourceRecord]:
        top_n = int(config.input.fetch.get("top_n") or 10)
        source_tag = str(config.input.source.get("source_tag") or "dev_community")
        resp = http_get(V2EX_HOT_API, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return []
        topics = resp.json()
        if not isinstance(topics, list):
            return []

        records: list[SourceRecord] = []
        for topic in topics[:top_n]:
            topic_id = topic.get("id")
            if not topic_id:
                continue
            author = topic.get("member", {}).get("username", "")
            title = topic.get("title", "")
            post_content = _extract_post_content(topic)
            url = topic.get("url") or f"https://www.v2ex.com/t/{topic_id}"
            records.append(
                SourceRecord(
                    identity=f"v2ex:{topic_id}",
                    url=url,
                    title=title,
                    content=post_content,
                    metrics={"replies": topic.get("replies", 0), "clicks": 0},
                    extra={
                        "topic_id": topic_id,
                        "node": topic.get("node", {}).get("title", ""),
                        "rank_type": "top_replies",
                        "source_tag": source_tag,
                    },
                    context_content={
                        "post_title": title,
                        "post_content": post_content,
                        "subtles": [],
                        "top_comments": [],
                    },
                    author_id=author,
                    author_url=f"https://www.v2ex.com/member/{author}" if author else "",
                    source_published_date=datetime.fromtimestamp(topic.get("created", 0), tz=timezone.utc)
                    if topic.get("created")
                    else None,
                )
            )
        return records

    def enrich(self, ctx: RunContext, records: list[SourceRecord], config: ScraperConfig) -> list[SourceRecord]:
        fetch = config.input.fetch
        max_fetch = int(fetch.get("max_replies_to_fetch") or 30)
        max_keep = int(fetch.get("max_replies_to_keep") or 15)
        fetch_replies = enrich_enabled(config, "top_replies")
        for record in records:
            page_info = {"clicks": 0, "post_content": "", "subtles": [], "reply_thanks": {}}
            try:
                page = http_get(record.url, headers=HEADERS, timeout=10)
                if page.status_code == 200:
                    page_info = _parse_topic_page(page.text)
            except Exception:
                pass
            record.metrics["clicks"] = page_info["clicks"]
            if not record.context_content.get("post_content") and page_info["post_content"]:
                record.context_content["post_content"] = page_info["post_content"]
            if page_info["subtles"]:
                record.context_content["subtles"] = page_info["subtles"]

            top_replies: list[dict] = []
            if fetch_replies:
                topic_id = record.extra.get("topic_id")
                if topic_id:
                    top_replies = _top_replies(
                        _fetch_replies(int(topic_id), max_fetch),
                        max_keep,
                        html_thanks=page_info["reply_thanks"],
                    )
                    record.context_content["top_comments"] = top_replies
                    record.context_content["top_comments_basis"] = "reply_thanked"
            record.content = _build_discussion(record, top_replies)
        return records

    def prune(self, ctx: RunContext, records: list[SourceRecord], config: ScraperConfig) -> list[SourceRecord]:
        limit = int(config.input.fetch.get("top_clicked_limit") or 10)
        ranked = sorted(
            records,
            key=lambda record: (
                int(record.metrics.get("replies") or 0),
                record.source_published_date or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        for rank, record in enumerate(ranked[:limit], start=1):
            record.extra["rank"] = rank
        return ranked[:limit]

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
            context_content=record.context_content,
            published_at=record.source_published_date,
        )
