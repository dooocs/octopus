"""Short-lived, source-scoped results from the Mac. Never cache a partial browser page."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Any
from urllib.parse import urlsplit

from crawler.core.contracts import RunContext, ScraperConfig

CHINA = timezone(timedelta(hours=8))
HANDLE = re.compile(r"[a-zA-Z0-9_]{1,15}")
ID = re.compile(r"[0-9]{1,22}")


def stamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not dt.tzinfo:
        raise ValueError("missing timezone")
    return dt.astimezone(timezone.utc)


def parse_created_at(value: str) -> datetime:
    """Parse RFC 2822 or ISO 8601 tweet timestamps."""
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class MediaRef:
    type: str  # photo | video | animated_gif
    url: str  # image URL: the photo itself, or a video's cover
    width: int | None = None
    height: int | None = None
    key: str | None = None
    video_url: str | None = None
    duration_ms: int | None = None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def media_of(raw: dict[str, Any]) -> list[MediaRef]:
    """Photos and video covers attached to a normalized tweet payload."""
    container = raw.get("extendedEntities") or raw.get("extended_entities") or {}
    items = container.get("media") if isinstance(container, dict) else None
    if not items and isinstance(raw.get("media"), list):
        items = raw["media"]
    refs: list[MediaRef] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = item.get("media_url_https") or item.get("media_url") or item.get("url")
        if not url or not str(url).startswith("http"):
            continue
        info = item.get("original_info") or {}
        kind = str(item.get("type") or "photo")
        key = item.get("media_key") or item.get("id_str") or item.get("id")
        refs.append(
            MediaRef(
                type=kind,
                url=str(url),
                width=_int_or_none(info.get("width")),
                height=_int_or_none(info.get("height")),
                key=str(key) if key else None,
            )
        )
    return refs


def _image(value: str) -> str:
    if value and (not value.startswith("https://pbs.twimg.com/") or
                  urlsplit(value).netloc != "pbs.twimg.com" or len(value) > 1500):
        raise ValueError("invalid media origin")
    return value


def as_tweet(item: dict, allowed: set[str] | None, start: datetime, end: datetime) -> dict:
    """Rebuild the existing adapter input; never trust URLs or nested payloads from a device."""
    handle, tid, text = item["handle"], item["id"], item["text"]
    if not HANDLE.fullmatch(handle) or not ID.fullmatch(tid) or not start <= stamp(item["at"]) < end:
        raise ValueError("invalid tweet identity or time")
    if allowed is not None and handle.lower() not in allowed:
        raise ValueError("unrequested author")
    if not isinstance(text, str) or len(text) > 50000 or item.get("truncated") is not False:
        raise ValueError("invalid or folded text")
    photos = [{"type": "photo", "media_url_https": _image(src)} for src in item.get("photos", [])]
    videos = [{"type": "video", "media_url_https": _image(src)} for src in item.get("videos", [])]
    media = [*photos, *videos]
    if not text.strip() and not media:
        raise ValueError("empty tweet")
    if item.get("kind") not in ("original", "thread_reply", "quote"):
        raise ValueError("indeterminate post kind")
    raw = {
        "id": tid, "createdAt": item["at"], "text": text, "lang": str(item.get("lang", ""))[:12],
        "url": f"https://x.com/{handle}/status/{tid}",
        "author": {"userName": handle, "name": str(item.get("name") or handle)[:120],
                   "profilePicture": _image(item.get("avatar", ""))},
        "extendedEntities": {"media": media}, "isQuote": item["kind"] == "quote",
    }
    for metric in ("like", "reply", "retweet", "view"):
        count = item.get(metric, 0)
        if type(count) is not int or not 0 <= count < 10**13:
            raise ValueError("invalid count")
        raw[metric + "Count"] = count
    if item["kind"] == "thread_reply":
        if not ID.fullmatch(item["parent"]) or not ID.fullmatch(item["root"]):
            raise ValueError("invalid thread")
        raw.update(isReply=True, inReplyToId=item["parent"], conversationId=item["root"])
    return raw


@dataclass
class Coverage:
    until: datetime
    tweets: dict[str, tuple[dict, str]] = field(default_factory=dict)
    accounts: set[str] = field(default_factory=set)
    keywords: set[str] = field(default_factory=set)
    rejected: int = 0


def select_windows(ctx: RunContext, config: ScraperConfig, since: datetime, now: datetime) -> Coverage:
    """Use one common watermark. The next poll starts from the committed local end time."""
    result = Coverage(now)
    account_set = {str(a).strip().lstrip("@").lower() for a in config.input.source.get("watch_accounts", [])}
    keywords = set(config.input.source.get("tracked_keywords", []))
    feed = config.scraper == "twitter_feed"
    hourly = config.sub_source_type == "x_feed_accounts"
    age = timedelta(minutes=90) if hourly else timedelta(hours=24)
    cursor = stamp(ctx.state["feed_cursor"]) if feed and ctx.state.get("feed_cursor") else None
    max_lookback_hours = int(config.input.fetch.get("max_lookback_hours") or 24)
    overlap_minutes = int(config.input.fetch.get("overlap_minutes") or 5)
    max_age_days = int(config.input.fetch.get("max_age_days") or 2)
    for window in ctx.local_windows:  # RPC returns newest first
        try:
            kind = window["kind"]
            end, start = stamp(window["end_at"]), stamp(window["start_at"])
            if not (now - age <= end <= now + timedelta(seconds=60)):
                continue
            if (result.accounts or result.keywords) and result.until != end:
                continue
            if feed and cursor and end <= cursor:
                continue
            if hourly:
                window_since = since
            elif feed:
                earliest = end - timedelta(hours=max_lookback_hours)
                window_since = earliest if cursor is None else max(earliest, cursor - timedelta(minutes=overlap_minutes))
            else:
                window_since = end - timedelta(days=max_age_days)
            if not (start <= window_since < end):
                continue
            if window["config_id"] != config.id or kind not in (("feed",) if feed else ("keyword", "account")):
                continue
            targets = set(window["targets"])
            if not targets or not isinstance(window["items"], list):
                continue
            if kind == "keyword":
                if not targets <= keywords or len(targets) != 1:
                    continue
                allowed = None
            else:
                allowed = {a.strip().lstrip("@").lower() for a in targets}
                if not allowed <= account_set:
                    continue
            rows = [as_tweet(i, allowed, start, end) for i in window["items"]]
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            result.rejected += 1
            print("::warning::Rejected invalid local X window")
            continue
        result.until = end
        if allowed is None:
            result.keywords.update(targets)
        else:
            result.accounts.update(allowed)
        for row in rows:
            if stamp(row["createdAt"]) >= window_since:
                result.tweets.setdefault(row["id"], (row, kind))
    print(f"X local: accounts={len(result.accounts)}/{len(account_set)} "
          f"keywords={len(result.keywords)}/{len(keywords)} tweets={len(result.tweets)} "
          f"until={result.until.isoformat()}")
    return result
