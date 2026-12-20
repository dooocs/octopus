"""Daily X account and keyword adapter backed exclusively by Mac local collection windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from crawler.core.contracts import ChannelSpec, RawItem, RunContext, ScraperConfig, SourceAdapterBase, SourceRecord
from crawler.core.registry import register_adapter

from .spec_helpers import INTEGER, STRING_ARRAY, default_input, input_schema
from .x_local import parse_created_at, select_windows


@dataclass
class _Tweet:
    id: str
    url: str
    author: str
    author_id: str
    author_name: str
    author_verified: bool
    author_followers: int
    text: str
    likes: int
    retweets: int
    replies: int
    quotes: int
    views: int
    is_reply: bool
    lang: str
    created_at: datetime


def _parse_twitter_date(value: str) -> datetime:
    return parse_created_at(value)


@register_adapter
class TwitterAdapter(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="twitter_twscrape",
        label="Twitter / X（本机采集）",
        group="Social",
        default_source_type="social",
        default_item_type="post",
        input_schema_version=1,
        input_schema=input_schema(
            source={"watch_accounts": STRING_ARRAY, "tracked_keywords": STRING_ARRAY},
            fetch={"max_age_days": INTEGER},
            filters={"timeline_min_faves": INTEGER, "min_likes": INTEGER},
        ),
        default_input=default_input(
            source={"watch_accounts": [], "tracked_keywords": []},
            fetch={"max_age_days": 2},
            filters={"timeline_min_faves": 50},
        ),
        required_secrets=[],
        description="读取 Mac 本机采集上传的关注账号和关键词命中推文。",
    )

    def discover(self, ctx: RunContext, config: ScraperConfig) -> list[SourceRecord]:
        max_age = int(config.input.fetch.get("max_age_days") or 2)
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=max_age)
        local = select_windows(ctx, config, cutoff, now)
        if not local.accounts and not local.keywords:
            raise RuntimeError(f"No fresh local X windows for {config.sub_source_type}")

        missing_keywords = [str(k) for k in config.input.source.get("tracked_keywords", []) if k not in local.keywords]
        missing_accounts = [
            str(a) for a in config.input.source.get("watch_accounts", [])
            if str(a).strip().lstrip("@").lower() not in local.accounts
        ]
        if missing_accounts or missing_keywords:
            print(
                f"::warning::twitter_twscrape partial local coverage for {config.sub_source_type}: "
                f"missing_accounts={len(missing_accounts)}, missing_keywords={len(missing_keywords)}"
            )

        seen: set[str] = set()
        effective_cutoff = local.until - timedelta(days=max_age)
        records: list[SourceRecord] = []
        for raw, via in local.tweets.values():
            record = self._to_record(self._from_local_payload(raw), effective_cutoff, seen, discover_via=via)
            if record:
                records.append(record)
        return records

    def prune(self, ctx: RunContext, records: list[SourceRecord], config: ScraperConfig) -> list[SourceRecord]:
        min_likes = int(config.input.filters.get("min_likes") or 100)
        timeline_min_faves = int(config.input.filters.get("timeline_min_faves") or 50)
        pruned: list[SourceRecord] = []
        for record in records:
            likes = int(record.metrics.get("likes") or 0)
            threshold = min_likes if record.extra.get("discover_via") == "keyword" else timeline_min_faves
            if likes >= threshold:
                pruned.append(record)
        return pruned

    def _from_local_payload(self, raw: dict) -> _Tweet:
        author = raw.get("author") or {}
        return _Tweet(
            id=str(raw["id"]),
            url=raw.get("url") or f"https://x.com/{author.get('userName', 'i')}/status/{raw['id']}",
            author=author.get("userName", ""),
            author_id=str(author.get("id", "")),
            author_name=author.get("name", ""),
            author_verified=bool(author.get("isBlueVerified", False)),
            author_followers=int(author.get("followers") or 0),
            text=raw.get("text", ""),
            likes=int(raw.get("likeCount") or 0),
            retweets=int(raw.get("retweetCount") or 0),
            replies=int(raw.get("replyCount") or 0),
            quotes=int(raw.get("quoteCount") or 0),
            views=int(raw.get("viewCount") or 0),
            is_reply=bool(raw.get("isReply", False)),
            lang=raw.get("lang", ""),
            created_at=_parse_twitter_date(raw["createdAt"]),
        )

    def _to_record(self, tweet: _Tweet, cutoff: datetime, seen: set[str], *, discover_via: str) -> SourceRecord | None:
        if tweet.id in seen or tweet.created_at < cutoff or tweet.is_reply:
            return None
        seen.add(tweet.id)
        return SourceRecord(
            identity=f"tweet:{tweet.id}",
            url=tweet.url,
            title=tweet.text[:100],
            content=tweet.text,
            metrics={"likes": tweet.likes, "retweets": tweet.retweets, "replies": tweet.replies, "views": tweet.views},
            extra={
                "tweet_id": tweet.id,
                "discover_via": discover_via,
                "display_name": tweet.author_name,
                "verified": tweet.author_verified,
                "followers": tweet.author_followers,
            },
            author_id=tweet.author,
            author_url=f"https://x.com/{tweet.author}",
            source_published_date=tweet.created_at,
        )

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
