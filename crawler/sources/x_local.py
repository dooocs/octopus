"""Short-lived, source-scoped results from the Mac. Never cache a partial browser page."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from crawler.core.contracts import RunContext, ScraperConfig

CHINA = timezone(timedelta(hours=8))
HANDLE = re.compile(r"[a-zA-Z0-9_]{1,15}")
ID = re.compile(r"[0-9]{1,22}")


def stamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        raise ValueError("missing timezone")
    return dt.astimezone(timezone.utc)


def _image(value: str) -> str:
    if value and (not value.startswith("https://pbs.twimg.com/") or
                  urlsplit(value).netloc != "pbs.twimg.com" or len(value) > 1500):
        raise ValueError("invalid media origin")
    return value


def as_tweet(item: dict, allowed: set[str] | None, start: datetime, end: datetime) -> dict:
    """Rebuild the existing adapter input; never trust URLs or nested API payloads from a device."""
    handle, tid, text = item["handle"], item["id"], item["text"]
    if not HANDLE.fullmatch(handle) or not ID.fullmatch(tid) or not start <= stamp(item["at"]) < end:
        raise ValueError("invalid tweet identity or time")
    if allowed is not None and handle.lower() not in allowed:
        raise ValueError("unrequested author")
    if not isinstance(text, str) or len(text) > 50000 or item.get("truncated") is not False:
        raise ValueError("invalid or folded text")
    photos = [{"type": "photo", "media_url_https": _image(src)} for src in item.get("photos", [])]
    if not text.strip() and not photos:
        raise ValueError("empty tweet")
    if item.get("kind") not in ("original", "thread_reply", "quote"):
        raise ValueError("indeterminate post kind")
    raw = {
        "id": tid, "createdAt": item["at"], "text": text, "lang": str(item.get("lang", ""))[:12],
        "url": f"https://x.com/{handle}/status/{tid}",
        "author": {"userName": handle, "name": str(item.get("name") or handle)[:120],
                   "profilePicture": _image(item.get("avatar", ""))},
        "extendedEntities": {"media": photos}, "isQuote": item["kind"] == "quote",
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


def select_windows(ctx: RunContext, config: ScraperConfig, since: datetime, now: datetime) -> Coverage:
    """Use one common watermark. The next poll starts there, even for a mixed local/API run."""
    result = Coverage(now)
    account_set = {str(a).strip().lstrip("@").lower() for a in config.input.source.get("watch_accounts", [])}
    keywords = set(config.input.source.get("tracked_keywords", []))
    feed = config.scraper == "twitter_feed"
    hourly = config.sub_source_type == "x_feed_accounts"
    age = timedelta(minutes=25 if hourly else 90)
    for window in ctx.local_windows:  # RPC returns newest first
        try:
            kind = window["kind"]
            end, start = stamp(window["end_at"]), stamp(window["start_at"])
            if not (now-age <= end <= now and start <= since < end):
                continue
            if (result.accounts or result.keywords) and result.until != end:
                continue
            if not hourly and end.astimezone(CHINA).date().isoformat() != ctx.snapshot_date:
                continue
            if feed and ctx.state.get("feed_cursor") and end <= stamp(ctx.state["feed_cursor"]):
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
            print("::warning::Rejected invalid local X window")
            continue
        result.until = end
        if allowed is None:
            result.keywords.update(targets)
        else:
            result.accounts.update(allowed)
        for row in rows:
            if stamp(row["createdAt"]) >= since:
                result.tweets.setdefault(row["id"], (row, kind))
    print(f"X local: accounts={len(result.accounts)}/{len(account_set)} "
          f"keywords={len(result.keywords)}/{len(keywords)} tweets={len(result.tweets)} "
          f"until={result.until.isoformat()}")
    return result
