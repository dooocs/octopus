"""Refresh follower counts for feed creators in public.octp_feed_creators.

Sources:
- X (`x`): public FxTwitter user endpoint (`https://api.fxtwitter.com/<handle>`)
- Instagram (`instagram`): public profile HTML (`parse_profile_followers`, run on Mac)
- Naver (`naver`): public mobile blog API (`https://m.blog.naver.com/api/blogs/<account>`)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from crawler.sources.instagram_local import fetch_html, parse_profile_followers
from infra.supabase import SupabaseRestClient, SupabaseTable

USER_AGENT = "AmazingIndex/1.0 (+https://www.amazingindex.com/about)"
SUPPORTED_PLATFORMS = ("x", "instagram", "naver")


def fetch_x_followers(account: str) -> int | None:
    handle = account.strip().lstrip("@")
    if not handle:
        return None
    req = Request(f"https://api.fxtwitter.com/{quote(handle, safe='')}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=15) as res:
        payload = json.load(res)
    user = payload.get("user") if isinstance(payload, dict) else None
    if not isinstance(user, dict):
        return None
    screen_name = str(user.get("screen_name") or "").lower()
    if screen_name and screen_name != handle.lower():
        return None
    count = user.get("followers")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return count
    return None


def fetch_instagram_followers(account: str) -> int | None:
    handle = account.strip().lower()
    if not handle:
        return None
    _, html_text = fetch_html(f"https://www.instagram.com/{quote(handle, safe='')}/")
    return parse_profile_followers(handle, html_text)


def fetch_naver_followers(account: str) -> int | None:
    handle = account.strip()
    if not handle:
        return None
    encoded = quote(handle, safe="")
    req = Request(
        f"https://m.blog.naver.com/api/blogs/{encoded}",
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Referer": f"https://m.blog.naver.com/{encoded}",
        },
    )
    with urlopen(req, timeout=15) as res:
        payload = json.load(res)
    result = payload.get("result") if isinstance(payload, dict) else None
    count = result.get("subscriberCount") if isinstance(result, dict) else None
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return count
    return None


FETCHERS = {
    "x": fetch_x_followers,
    "instagram": fetch_instagram_followers,
    "naver": fetch_naver_followers,
}


def is_stale(updated_at: str | None, now: datetime, stale_days: int) -> bool:
    if not updated_at:
        return True
    try:
        dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt.astimezone(timezone.utc)) >= timedelta(days=stale_days)


def load_creators(table: SupabaseTable) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = table.select({
            "select": "creator_key,platform,account,enabled,visible,followers_count,followers_updated_at",
            "order": "creator_key.asc",
            "limit": "200",
            "offset": str(offset),
        })
        rows.extend(page)
        if len(page) < 200:
            return rows
        offset += len(page)


def sync_followers(
    table: SupabaseTable,
    *,
    platforms: tuple[str, ...] = ("x", "naver"),
    stale_days: int = 7,
    force: bool = False,
    limit: int = 200,
    pause_seconds: float = 0.2,
    now: datetime | None = None,
    fetchers: dict[str, Any] = FETCHERS,
) -> dict[str, int]:
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    wanted = set(platforms)
    creators = load_creators(table)
    updated = failed = skipped_fresh = 0
    processed = 0
    for row in creators:
        platform = str(row.get("platform") or "")
        if platform not in wanted or platform not in fetchers:
            continue
        if not row.get("enabled") and not row.get("visible"):
            continue
        if not force and not is_stale(row.get("followers_updated_at"), current, stale_days):
            skipped_fresh += 1
            continue
        if processed >= limit:
            break
        if processed > 0 and pause_seconds > 0:
            time.sleep(pause_seconds)
        processed += 1
        key = str(row["creator_key"])
        account = str(row["account"])
        try:
            count = fetchers[platform](account)
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            failed += 1
            print(f"  followers failed: {platform}/{account} ({type(exc).__name__})", flush=True)
            continue
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            failed += 1
            print(f"  followers missing: {platform}/{account}", flush=True)
            continue
        table.update(
            {"creator_key": f"eq.{key}"},
            {"followers_count": count, "followers_updated_at": current.isoformat()},
        )
        updated += 1
    print(f"Synced followers: updated={updated} failed={failed} skipped_fresh={skipped_fresh}", flush=True)
    return {"updated": updated, "failed": failed, "skipped_fresh": skipped_fresh}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platforms", default="x,naver", help="Comma-separated platforms: x,instagram,naver")
    parser.add_argument("--stale-days", type=int, default=7, help="Only refresh rows older than N days")
    parser.add_argument("--force", action="store_true", help="Refresh even fresh rows")
    parser.add_argument("--limit", type=int, default=200, help="Max creators to fetch per run")
    parser.add_argument("--pause", type=float, default=0.2, help="Pause between requests in seconds")
    args = parser.parse_args()
    platforms = tuple(p.strip().lower() for p in args.platforms.split(",") if p.strip())
    invalid = [p for p in platforms if p not in SUPPORTED_PLATFORMS]
    if invalid:
        raise SystemExit(f"Unsupported platforms: {', '.join(invalid)}")
    client = SupabaseRestClient.from_env()
    table = SupabaseTable(client, "octp_feed_creators")
    sync_followers(
        table,
        platforms=platforms,
        stale_days=max(0, args.stale_days),
        force=args.force,
        limit=max(1, args.limit),
        pause_seconds=max(0.0, args.pause),
    )


if __name__ == "__main__":
    main()
