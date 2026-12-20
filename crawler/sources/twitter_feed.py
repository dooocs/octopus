"""Original posts of watched X accounts, one time window per run (the 动态 tab).

Design: docs/feed-pipeline-design.md §4 & docs/x-local-collector.md.

- Source: validated local collection windows uploaded by the Mac collector
  (`octp_x.windows`). No third-party X API provider is used.
- Window: from the cursor the last successful run left in the scraper state
  (minus a small overlap) to the committed local window end time. The cursor
  only moves when at least one local window was accepted and the task succeeds.
- Kept: original posts and the author's replies to themselves (threads).
  Dropped: retweets, quote posts, replies to other accounts. Each tweet is its
  own raw_item; threads are merged by the processing layer from
  context_content.thread.
- Text: t.co links are resolved before storing (clean_text): the link X
  appends for the tweet's own photo/video is removed (the media itself is in
  context_content.media and archived to OSS), every other t.co link becomes
  its expanded URL.
- Media: photos, video covers, and avatars are archived to OSS (media/x/…).
  X's own URLs are never stored: normalize strips them, and media that failed
  to archive is dropped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
from typing import Any

from crawler.core.contracts import (
    ChannelSpec,
    RawItem,
    RunContext,
    ScraperConfig,
    SourceAdapterBase,
    SourceRecord,
    enrich_enabled,
)
from crawler.core.registry import register_adapter
from infra.gateways.oss import OSS_CUSTOM_DOMAIN, archive_media, archive_video

from .spec_helpers import INTEGER, STRING_ARRAY, default_input, input_schema
from .x_local import media_of, parse_created_at, select_windows

MEDIA_PREFIX = "media/x"
CURSOR_KEY = "feed_cursor"

KIND_ORIGINAL = "original"
KIND_THREAD = "thread_reply"
KIND_RETWEET = "retweet"
KIND_QUOTE = "quote"
KIND_REPLY = "reply"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_cursor(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fetch_window(state: dict[str, Any], now: datetime, *, max_lookback_hours: int, overlap_minutes: int) -> tuple[datetime, datetime]:
    """[since, until) of this run."""
    earliest = now - timedelta(hours=max_lookback_hours)
    cursor = _parse_cursor(state.get(CURSOR_KEY))
    since = earliest if cursor is None else max(earliest, cursor - timedelta(minutes=overlap_minutes))
    return since, now


# A link to a tweet: x.com/<user>/status/<id> (also twitter.com, mobile., www.).
_STATUS_LINK = re.compile(r"^https?://(?:(?:www|mobile)\.)?(?:x|twitter)\.com/\w+/status(?:es)?/(\d+)", re.I)
_RETWEET_KEYS = ("retweeted_tweet", "retweetedTweet", "retweeted_status")
_QUOTE_KEYS = ("quoted_tweet", "quotedTweet", "quoted_status", "quoted_status_id", "quotedTweetId", "quoted_status_id_str")
_QUOTE_FLAGS = ("is_quote_status", "isQuote", "isQuoteStatus")


def links_to_other_tweet(raw: dict[str, Any]) -> bool:
    """The post carries a link to another tweet: it shows up as a bare link on the site."""
    own_id = str(raw.get("id") or "")
    entities = raw.get("entities") or {}
    for item in (entities.get("urls") if isinstance(entities, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        match = _STATUS_LINK.match(str(item.get("expanded_url") or ""))
        if match and match.group(1) != own_id:
            return True
    return False


def classify(raw: dict[str, Any]) -> str:
    """Only original posts and the author's own threads are shown on the site.

    A retweet or quote shows the author's words without the post they are
    about, so both are dropped, whichever key the payload uses for them; a
    post that links to another tweet is treated as a quote for the same reason.
    """
    author_id = str((raw.get("author") or {}).get("id") or "")
    text = str(raw.get("text") or "")
    if any(raw.get(k) for k in _RETWEET_KEYS) or text.startswith("RT @"):
        return KIND_RETWEET
    if any(raw.get(k) for k in _QUOTE_KEYS) or any(raw.get(k) is True for k in _QUOTE_FLAGS) or links_to_other_tweet(raw):
        return KIND_QUOTE
    if raw.get("isReply") or raw.get("inReplyToId"):
        reply_to = str(raw.get("inReplyToUserId") or "")
        return KIND_THREAD if reply_to and reply_to == author_id else KIND_REPLY
    return KIND_ORIGINAL


_TRAILING_SPACE = re.compile(r"[ \t]+(?=\n|$)")
_EXTRA_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(raw: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    """Tweet text with t.co resolved, and the links it contains.

    Returns (text, links): links are [{"url": expanded, "display_url": …}] in
    order of appearance, for the site to label long URLs.
    """
    text = str(raw.get("text") or "")
    container = raw.get("extendedEntities") or raw.get("extended_entities") or {}
    for item in (container.get("media") if isinstance(container, dict) else None) or []:
        if isinstance(item, dict) and item.get("url"):
            text = text.replace(str(item["url"]), "")
    links: list[dict[str, str]] = []
    entities = raw.get("entities") or {}
    for item in (entities.get("urls") if isinstance(entities, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        short, expanded = str(item.get("url") or ""), str(item.get("expanded_url") or "")
        if not short or not expanded:
            continue
        if short in text:
            text = text.replace(short, expanded)
            links.append({"url": expanded, "display_url": str(item.get("display_url") or expanded)})
    text = _EXTRA_BLANK_LINES.sub("\n\n", _TRAILING_SPACE.sub("", text)).strip()
    return text, links


def _normalize_handle(value: str) -> str:
    return value.strip().lstrip("@").lower()


@register_adapter
class TwitterFeedAdapter(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="twitter_feed",
        label="Twitter / X 动态（本机采集）",
        group="Social",
        default_source_type="social",
        default_item_type="post",
        input_schema_version=1,
        input_schema=input_schema(
            source={"watch_accounts": STRING_ARRAY},
            fetch={"max_lookback_hours": INTEGER, "overlap_minutes": INTEGER, "max_pages": INTEGER},
            enrich_names=["media_archive"],
        ),
        default_input=default_input(
            source={"watch_accounts": []},
            fetch={"max_lookback_hours": 24, "overlap_minutes": 5, "max_pages": 25},
            enrich=[{"name": "media_archive"}],
        ),
        required_secrets=[],
        supported_enrichers=["media_archive"],
        description="读取 Mac 本机采集上传的时间窗口，保留原创推文和作者自己的 thread（排除转推、引用、回复他人），图片和视频封面转存 OSS，不保存 X 原始媒体链接。",
    )

    def discover(self, ctx: RunContext, config: ScraperConfig) -> list[SourceRecord]:
        accounts = [_normalize_handle(str(a)) for a in config.input.source.get("watch_accounts", []) if str(a).strip()]
        accounts = list(dict.fromkeys(a for a in accounts if a))
        if not accounts:
            raise ValueError("twitter_feed needs at least one account in input.source.watch_accounts")
        fetch = config.input.fetch
        since, until = fetch_window(
            ctx.state,
            _utcnow(),
            max_lookback_hours=int(fetch.get("max_lookback_hours") or 24),
            overlap_minutes=int(fetch.get("overlap_minutes") or 5),
        )

        local = select_windows(ctx, config, since, until)
        if not local.accounts:
            cursor = _parse_cursor(ctx.state.get(CURSOR_KEY))
            if (
                config.sub_source_type == "x_feed_accounts"
                and not local.rejected
                and not ctx.local_windows
                and cursor is not None
                and (until - cursor) <= timedelta(hours=11)
            ):
                print(f"  twitter_feed: no newer local X window yet (cursor {cursor.isoformat()}); skipping until next Mac run")
                ctx.state["_noop"] = True
                return []
            if (
                config.sub_source_type == "x_feed_accounts"
                and not local.rejected
                and cursor is not None
                and (until - cursor) <= timedelta(hours=11)
                and all(
                    w.get("config_id") == config.id
                    and w.get("kind") == "feed"
                    and _parse_cursor(w.get("end_at")) is not None
                    and _parse_cursor(w.get("end_at")) <= cursor
                    for w in ctx.local_windows
                )
            ):
                print(f"  twitter_feed: latest local X window already consumed (cursor {cursor.isoformat()}); skipping")
                ctx.state["_noop"] = True
                return []
            raise RuntimeError(
                f"No fresh local X windows for {config.sub_source_type} (0/{len(accounts)} accounts covered)"
            )
        until = local.until
        missing = [a for a in accounts if a not in local.accounts]
        if missing:
            print(
                f"::warning::twitter_feed partial local coverage for {config.sub_source_type}: "
                f"{len(local.accounts)}/{len(accounts)} accounts covered, missing={len(missing)}"
            )
            ctx.state["feed_errors"] = {a: "Missing local X window" for a in missing}
        else:
            ctx.state.pop("feed_errors", None)

        tweets = {key: item for key, (item, _) in local.tweets.items()}
        print(
            f"  twitter_feed window {since.isoformat()} → {until.isoformat()}: "
            f"{len(tweets)} tweets from local ({len(local.accounts)}/{len(accounts)} accounts)"
        )
        ctx.state[CURSOR_KEY] = until.isoformat()
        ctx.state["last_window"] = {
            "since": since.isoformat(),
            "until": until.isoformat(),
            "tweets": len(tweets),
            "requests": 0,
            "covered_accounts": len(local.accounts),
            "total_accounts": len(accounts),
        }

        watched = set(accounts)
        records: list[SourceRecord] = []
        for raw in sorted(tweets.values(), key=lambda t: str(t.get("id"))):
            record = self._to_record(raw, watched)
            if record is not None:
                if str(raw["id"]) in local.tweets and raw.get("isReply"):
                    record.extra["kind"] = KIND_THREAD
                records.append(record)
        return records

    def prune(self, ctx: RunContext, records: list[SourceRecord], config: ScraperConfig) -> list[SourceRecord]:
        kept = [r for r in records if r.extra.get("kind") in (KIND_ORIGINAL, KIND_THREAD)]
        dropped: dict[str, int] = {}
        for record in records:
            kind = str(record.extra.get("kind"))
            if kind not in (KIND_ORIGINAL, KIND_THREAD):
                dropped[kind] = dropped.get(kind, 0) + 1
        if dropped:
            print(f"  twitter_feed dropped: {dropped}")
        return kept

    def enrich(self, ctx: RunContext, records: list[SourceRecord], config: ScraperConfig) -> list[SourceRecord]:
        if not enrich_enabled(config, "media_archive"):
            return records
        avatars: dict[str, dict[str, Any] | None] = {}
        stats = MediaStats()
        for record in records:
            record.context_content["media"] = archive_post_media(record.context_content.get("media", []), stats)
            avatar_source = record.extra.get("avatar_source_url")
            if avatar_source:
                if avatar_source not in avatars:
                    avatars[avatar_source] = archive_media(avatar_source, f"{MEDIA_PREFIX}/avatars")
                avatar = avatars[avatar_source]
                if avatar:
                    record.extra["avatar_url"] = avatar["url"]
        print(f"  twitter_feed media: {stats} avatars={sum(1 for a in avatars.values() if a)}")
        return records

    def normalize(self, ctx: RunContext, record: SourceRecord, config: ScraperConfig) -> RawItem:
        strip_x_sources(record.context_content, record.extra)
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

    def _to_record(self, raw: dict[str, Any], watched: set[str]) -> SourceRecord | None:
        author = raw.get("author") or {}
        handle = str(author.get("userName") or "")
        if _normalize_handle(handle) not in watched:
            return None
        tweet_id = str(raw["id"])
        text, links = clean_text(raw)
        kind = classify(raw)
        conversation_id = str(raw.get("conversationId") or tweet_id)
        url = f"https://x.com/{handle}/status/{tweet_id}"
        return SourceRecord(
            identity=f"tweet:{tweet_id}",
            url=url,
            title=text[:100] or f"@{handle} 发布了媒体内容",
            content=text,
            metrics={
                "likes": int(raw.get("likeCount") or 0),
                "retweets": int(raw.get("retweetCount") or 0),
                "replies": int(raw.get("replyCount") or 0),
                "quotes": int(raw.get("quoteCount") or 0),
                "views": int(raw.get("viewCount") or 0),
            },
            context_content={
                "thread": {
                    "conversation_id": conversation_id,
                    "is_root": kind == KIND_ORIGINAL and conversation_id == tweet_id,
                    "in_reply_to_id": str(raw.get("inReplyToId") or "") or None,
                },
                "media": [media_source(m) for m in media_of(raw)],
                "links": links,
            },
            extra={
                "tweet_id": tweet_id,
                "kind": kind,
                "lang": raw.get("lang") or "",
                "display_name": author.get("name") or handle,
                "author_platform_id": str(author.get("id") or ""),
                "avatar_source_url": _full_size_avatar(author.get("profilePicture")),
            },
            author_id=handle,
            author_url=f"https://x.com/{handle}",
            source_published_date=parse_created_at(str(raw["createdAt"])),
        )


VIDEO_TYPES = ("video", "animated_gif")
ARCHIVED_KEYS = ("type", "url", "key", "width", "height", "video_url", "video_key", "video_too_large", "duration_ms")


def media_source(m: Any) -> dict[str, Any]:
    """A MediaRef as a not-yet-archived media item."""
    item: dict[str, Any] = {"type": m.type, "source_url": m.url, "width": m.width, "height": m.height}
    if m.type in VIDEO_TYPES:
        item.update({"media_key": m.key, "video_source_url": m.video_url, "duration_ms": m.duration_ms})
    return item


def video_key(item: dict[str, Any]) -> str:
    """OSS key of a video: by X's media_key, so it is known before downloading."""
    raw = str(item.get("media_key") or "")
    if not raw:
        raw = hashlib.sha256(str(item.get("video_source_url") or "").split("?")[0].encode()).hexdigest()[:32]
    return f"{MEDIA_PREFIX}/video/{re.sub(r'[^0-9A-Za-z_-]', '_', raw)}.mp4"


@dataclass
class MediaStats:
    images: int = 0
    image_failed: int = 0
    videos: int = 0
    video_too_large: int = 0
    video_failed: int = 0
    video_missing: int = 0

    def __str__(self) -> str:
        return " ".join(f"{k}={v}" for k, v in self.__dict__.items())


def archive_post_media(items: list[dict[str, Any]], stats: MediaStats) -> list[dict[str, Any]]:
    """Archives a post's media to OSS; returns only the archived items, without X URLs."""
    archived: list[dict[str, Any]] = []
    for item in items:
        if item.get("url") and not item.get("source_url"):
            archived.append(item)
            continue
        cover = archive_media(str(item.get("source_url") or ""), MEDIA_PREFIX) if item.get("source_url") else None
        if cover is None:
            stats.image_failed += 1
            continue
        stats.images += 1
        out: dict[str, Any] = {"type": item.get("type"), "url": cover["url"], "key": cover["key"],
                               "width": item.get("width"), "height": item.get("height")}
        if item.get("type") in VIDEO_TYPES:
            if item.get("duration_ms"):
                out["duration_ms"] = item["duration_ms"]
            source = item.get("video_source_url")
            if not source:
                stats.video_missing += 1
            else:
                video = archive_video(str(source), video_key(item))
                if video and video.get("url"):
                    stats.videos += 1
                    out.update(video_url=video["url"], video_key=video["key"])
                elif video and video.get("too_large"):
                    stats.video_too_large += 1
                    out["video_too_large"] = True
                else:
                    stats.video_failed += 1
        archived.append(out)
    return archived


def strip_x_sources(context_content: dict[str, Any], extra: dict[str, Any]) -> bool:
    """Drops every X CDN URL from a feed row in place; returns whether anything changed."""
    changed = extra.pop("avatar_source_url", None) is not None
    media = context_content.get("media")
    if isinstance(media, list):
        kept = [
            {k: m[k] for k in ARCHIVED_KEYS if m.get(k) is not None}
            for m in media
            if isinstance(m, dict) and str(m.get("url") or "").startswith(f"https://{OSS_CUSTOM_DOMAIN}/")
        ]
        if kept != media:
            context_content["media"] = kept
            changed = True
    return changed


def _full_size_avatar(url: Any) -> str | None:
    if not url:
        return None
    return re.sub(r"_(?:normal|bigger|x96)\.", "_400x400.", str(url))
