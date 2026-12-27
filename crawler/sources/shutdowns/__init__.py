"""Product shutdown discovery. Site modules are loaded only in their own worker."""

from __future__ import annotations

from typing import Any

# Stable sub_source_type suffix in Octopus -> ID in the shutdown source catalog.
CATALOG = {
    "killedbyai": "SD01",
    "killedbyai_upcoming": "SD02",
    "killedbygoogle": "SD03",
    "killedbymicrosoft": "SD04",
    "ithome": "SD05",
    "36kr": "SD06",
    "sspai": "SD07",
    "v2ex": "SD08",
    "hn": "SD09",
    "github_changelog": "SD10",
    "theverge": "SD11",
    "techcrunch": "SD12",
}

TAG = "产品关闭"

# Authoritative default configs so dry-runs and initial deployments work before
# or alongside Supabase octp_scraper_configs rows.
DEFAULT_SOURCES: dict[str, dict[str, Any]] = {
    "killedbyai": {
        "name": "Killed by AI (Graveyard)",
        "news_url": "https://killedbyai.net/graveyard.json",
        "source_kind": "registry",
        "category_hint": "ai_saas",
        "priority": 10,
        "tags": ["AI", "SaaS", "停服档案"],
    },
    "killedbyai_upcoming": {
        "name": "Killed by AI (Coming Soon)",
        "news_url": "https://killedbyai.net/coming-soon.json",
        "source_kind": "registry",
        "category_hint": "ai_saas",
        "priority": 11,
        "tags": ["AI", "即将停服"],
    },
    "killedbygoogle": {
        "name": "Killed by Google",
        "news_url": "https://raw.githubusercontent.com/codyogden/killedbygoogle/main/graveyard.json",
        "source_kind": "registry",
        "category_hint": "big_tech",
        "priority": 12,
        "tags": ["Google", "大厂停服"],
    },
    "killedbymicrosoft": {
        "name": "Killed by Microsoft",
        "news_url": "https://raw.githubusercontent.com/fabianoriccardi/killed-by-microsoft/master/graveyard.json",
        "source_kind": "registry",
        "category_hint": "big_tech",
        "priority": 13,
        "tags": ["Microsoft", "大厂停服"],
    },
    "ithome": {
        "name": "IT之家 · 产品停服快讯",
        "news_url": "https://www.ithome.com/rss/",
        "source_kind": "media",
        "category_hint": "other",
        "priority": 20,
        "tags": ["国内科技", "游戏停服", "消费App"],
    },
    "36kr": {
        "name": "36氪 · 产品与业务关停",
        "news_url": "https://36kr.com/feed",
        "source_kind": "media",
        "category_hint": "other",
        "priority": 21,
        "tags": ["国内互联网", "创业公司"],
    },
    "sspai": {
        "name": "少数派 · 应用与服务停服",
        "news_url": "https://sspai.com/feed",
        "source_kind": "media",
        "category_hint": "consumer_app",
        "priority": 22,
        "tags": ["消费App", "效率工具"],
    },
    "v2ex": {
        "name": "V2EX · 社区停服线索",
        "news_url": "https://www.v2ex.com/api/topics/latest.json",
        "source_kind": "community",
        "category_hint": "dev_tool",
        "priority": 30,
        "tags": ["开发者社区", "国内服务"],
    },
    "hn": {
        "name": "Hacker News · Shutdown Signals",
        "news_url": "https://hn.algolia.com/api/v1/search_by_date",
        "source_kind": "community",
        "category_hint": "ai_saas",
        "priority": 31,
        "tags": ["全球科技", "SaaS", "开发者工具"],
    },
    "github_changelog": {
        "name": "GitHub Changelog · Deprecations",
        "news_url": "https://github.blog/changelog/feed/",
        "source_kind": "official",
        "category_hint": "dev_tool",
        "priority": 25,
        "tags": ["开发者工具", "官方弃用"],
    },
    "theverge": {
        "name": "The Verge · Tech & Gaming Shutdowns",
        "news_url": "https://www.theverge.com/rss/index.xml",
        "source_kind": "media",
        "category_hint": "consumer_app",
        "priority": 26,
        "tags": ["消费科技", "游戏", "海外产品"],
    },
    "techcrunch": {
        "name": "TechCrunch · Startup & Product Shutdowns",
        "news_url": "https://techcrunch.com/feed/",
        "source_kind": "media",
        "category_hint": "ai_saas",
        "priority": 27,
        "tags": ["创业公司", "SaaS", "AI"],
    },
}


def site_name(sub: str) -> str:
    name = sub.removeprefix("shutdowns_")
    if not sub.startswith("shutdowns_") or name not in CATALOG:
        raise ShutdownError("unknown_site", "validate_config", "核对 sub_source_type 与产品关闭解析器目录")
    return name


def module_name(site: str) -> str:
    return "kr36" if site == "36kr" else site


def default_config_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for slug, meta in DEFAULT_SOURCES.items():
        rows.append(
            {
                "id": None,
                "name": meta["name"],
                "scraper": "shutdowns",
                "enabled": True,
                "priority": meta["priority"],
                "source_type": "SHUTDOWN",
                "sub_source_type": f"shutdowns_{slug}",
                "item_type": "article",
                "input_schema_version": 1,
                "input": {
                    "source": {
                        "news_url": meta["news_url"],
                        "source_tag": TAG,
                        "metadata": {
                            "catalog_id": CATALOG[slug],
                            "source_kind": meta["source_kind"],
                            "category_hint": meta["category_hint"],
                            "tags": list(meta["tags"]),
                        },
                    },
                    "fetch": {"limit": 60},
                    "filters": {},
                    "enrich": [],
                },
            }
        )
    return sorted(rows, key=lambda r: (r["priority"], r["sub_source_type"]))


class ShutdownError(RuntimeError):
    """Only controlled diagnostic fields cross the worker boundary."""

    def __init__(self, code: str, stage: str, hint: str, **fields: Any):
        self.detail = dict(code=code, stage=stage, hint=hint, **fields)
        super().__init__(f"{code} [{stage}] {hint}")


def failure(exc: Exception, stage: str) -> dict[str, Any]:
    if isinstance(exc, ShutdownError):
        return dict(exc.detail)
    info: dict[str, Any] = dict(
        code=f"{stage}_error",
        stage=stage,
        exception=type(exc).__name__,
        hint="检查该来源的输入字段、运行阶段和数据库写入权限",
    )
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None:
        info["http_status"] = status
    return info
