from __future__ import annotations

from typing import Any

from .contracts import ChannelSpec, SourceAdapter
from .validation import validate_channel_spec

_ADAPTERS: dict[str, type[SourceAdapter]] = {}
_LOADED = False


def register_adapter(cls: type[SourceAdapter]) -> type[SourceAdapter]:
    spec = cls.spec
    validate_channel_spec(spec)
    _ADAPTERS[spec.scraper] = cls
    return cls


def get_adapter(scraper: str) -> type[SourceAdapter] | None:
    if scraper in _ADAPTERS:
        return _ADAPTERS[scraper]
    if scraper == "shutdowns":
        import crawler.sources.shutdowns.adapter  # noqa: F401

        return _ADAPTERS.get(scraper)
    _load_all()
    return _ADAPTERS.get(scraper)


def list_specs() -> list[ChannelSpec]:
    _load_all()
    return [adapter.spec for adapter in _ADAPTERS.values()]


def list_types() -> list[str]:
    return [spec.scraper for spec in list_specs()]


def export_specs() -> list[dict[str, Any]]:
    return [spec.to_public_dict() for spec in sorted(list_specs(), key=lambda item: item.scraper)]


def _load_all() -> None:
    global _LOADED
    if _LOADED:
        return
    import crawler.sources.ai_blog  # noqa: F401
    import crawler.sources.arxiv  # noqa: F401
    import crawler.sources.community_linuxdo  # noqa: F401
    import crawler.sources.community_v2ex  # noqa: F401
    import crawler.sources.deals.adapter  # noqa: F401
    import crawler.sources.devhunt  # noqa: F401
    import crawler.sources.fitness_photos  # noqa: F401
    import crawler.sources.github  # noqa: F401
    import crawler.sources.github_releases  # noqa: F401
    import crawler.sources.hackernews  # noqa: F401
    import crawler.sources.huggingface  # noqa: F401
    import crawler.sources.lobsters  # noqa: F401
    import crawler.sources.microlaunch  # noqa: F401
    import crawler.sources.openreview  # noqa: F401
    import crawler.sources.package_releases  # noqa: F401
    import crawler.sources.product_hunt  # noqa: F401
    import crawler.sources.reddit  # noqa: F401
    import crawler.sources.rss  # noqa: F401
    import crawler.sources.show_hn  # noqa: F401
    import crawler.sources.shutdowns.adapter  # noqa: F401
    import crawler.sources.trustmrr  # noqa: F401
    import crawler.sources.twitter  # noqa: F401
    import crawler.sources.twitter_feed  # noqa: F401
    import crawler.sources.uneed  # noqa: F401
    _LOADED = True
