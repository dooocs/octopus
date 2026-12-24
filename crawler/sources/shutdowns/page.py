"""Pure stdlib parsing helpers for product shutdown discovery. No DB or network imports."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from . import ShutdownError

CN = ZoneInfo("Asia/Shanghai")

# Real permanent shutdown / discontinuation / delisting signals (bilingual).
SHUTDOWN_SIGNAL_RE = re.compile(
    r"(?:"
    r"停服|停运|关停|停止运营|停止服务|终止运营|终止服务|正式下线|永久下线|全面下线|"
    r"宣布关闭|即将关闭|正式关闭|停止维护|停止更新|不再提供服务|不再支持|终止支持|"
    r"下架停售|停止销售|关闭服务器|停止运行|服务下线|业务关停|清退|"
    r"\b(?:shut(?:ting|s)?\s+down|sunset(?:ting|s)?|discontinu(?:e|ed|ing)|"
    r"wind(?:ing)?\s+down|clos(?:e|es|ing)\s+down|end[- ]of[- ]life|"
    r"deprecat(?:e|ed|ing|ion)|retir(?:e|ed|ing)\s+(?:the\s+)?(?:app|service|product|model|api|feature|platform|game)|"
    r"delist(?:ed|ing)|pull(?:ing|ed)?\s+the\s+plug|killing\s+off|"
    r"no\s+longer\s+(?:available|supported)|shut(?:ting)?\s+its\s+doors)\b"
    r")",
    re.I,
)

# High-frequency false positives: temporary maintenance, physical closures, macro news, UI toggles.
NON_PRODUCT_NOISE_RE = re.compile(
    r"(?:"
    r"停服维护|停机维护|例行维护|更新维护|停服更新|停机更新|维护公告|服务器维护|临时维护|计划维护|"
    r"临时停服|停服\s*\d+\s*小时|停机\s*\d+\s*小时|恢复运营|已恢复服务|宕机恢复|"
    r"股市收盘|A股收盘|收盘跌|收盘涨|美股收盘|港股收盘|停牌|退市风险警示|"
    r"门店关闭|关闭门店|撤店|闭店|工厂停产|道路封闭|高速封闭|景区闭园|闭馆|停水|停电|"
    r"航班停飞|列车停运|公交停运|地铁停运|航线停运|客运停运|停课|休市|"
    r"如何关闭|怎么关闭|关闭广告|关闭通知|关闭弹窗|关闭定位|关闭自动续费|关闭评论|账号注销|封号|禁言|"
    r"\b(?:scheduled\s+maintenance|maintenance\s+window|temporary\s+(?:outage|downtime)|"
    r"service\s+restored|outage\s+resolved|government\s+shutdown|store\s+closings?|"
    r"factory\s+shutdown|plant\s+closure|road\s+closure|stock\s+market\s+close|"
    r"how\s+to\s+(?:turn\s+off|disable)|disable\s+notifications?)\b"
    r")",
    re.I,
)

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_CN_SAME_DAY_RE = re.compile(
    r"(?:今日|今天|即日起|今日起|今天起)(?:起|正式|全面)?(?:停服|停运|关停|停止运营|停止服务|下线|终止运营|终止服务|关闭服务器)"
)
_EN_SAME_DAY_RE = re.compile(
    r"\b(?:shut(?:ting|s)?\s+down|clos(?:e|es|ing)\s+down|end(?:s|ing)?|discontinu(?:e|es|ed|ing)|offline|retir(?:e|es|ing))"
    r"(?:\s+[a-z0-9'-]+){0,5}\s+(?:today|effectively\s+immediately|immediately)\b",
    re.I,
)

_CN_FULL_DATE = r"(?P<y>20\d{2})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]?"
_CN_MD_DATE = r"(?<!\d)(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]"
_ISO_DATE = r"(?<!\d)(?P<y>20\d{2})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})(?!\d)"
_EN_MDY_DATE = (
    r"\b(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y>20\d{2})\b"
)
_EN_DMY_DATE = (
    r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?,?\s+(?P<y>20\d{2})\b"
)

_SHUTDOWN_CONTEXT_RE = re.compile(
    r"(?:将于|定于|拟于|自|截至|截止|停服|停运|关停|停止运营|停止服务|下线|终止运营|终止服务|关闭服务器|"
    r"shut(?:ting|s)?\s+down|sunset(?:ting|s)?|discontinu(?:e|ed|ing)|clos(?:e|es|ing)|"
    r"end[- ]of[- ]life|deprecat(?:e|ed|ing)|retir(?:e|ed|ing)|delist(?:ed|ing)|offline)",
    re.I,
)

_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "game",
        re.compile(
            r"游戏|手游|网游|国服|端游|Steam|PlayStation|Xbox|Nintendo|米哈游|网易游戏|腾讯游戏|"
            r"育碧|暴雪|B站游戏|二次元|\b(?:game|gaming|mmorpg|esports|steam|xbox|playstation|delisted\s+game)\b",
            re.I,
        ),
    ),
    (
        "ai_saas",
        re.compile(
            r"大模型|AI\s|人工智能|智能体|ChatGPT|Claude|Copilot|GPT-|Gemini|LLM|SaaS|"
            r"\b(?:ai|llm|chatbot|copilot|saas|startup|openai|anthropic|perplexity|midjourney|sora|model)\b",
            re.I,
        ),
    ),
    (
        "dev_tool",
        re.compile(
            r"开发者|API|SDK|开源|云函数|代码托管|CI/CD|数据库|CLI|插件|"
            r"\b(?:api|sdk|github|gitlab|developer|devops|runtime|framework|library|package|npm|pypi|open[- ]source)\b",
            re.I,
        ),
    ),
    (
        "hardware",
        re.compile(
            r"硬件|手环|手表|路由器|摄像头|智能音箱|VR|头显|手机停产|"
            r"\b(?:hardware|device|router|camera|headset|wearable|smartwatch|chromecast|pin|speaker)\b",
            re.I,
        ),
    ),
    (
        "big_tech",
        re.compile(
            r"腾讯|阿里|百度|字节|抖音|京东|美团|华为|小米|网易|快手|B站|微博|"
            r"\b(?:google|microsoft|apple|amazon|meta|aws|azure|oracle|ibm|yahoo|adobe|salesforce)\b",
            re.I,
        ),
    ),
    (
        "consumer_app",
        re.compile(
            r"App|应用|客户端|小程序|阅读器|音乐|视频|网盘|浏览器|笔记|输入法|社交|电商|直播|播客|"
            r"\b(?:app|mobile|browser|messenger|streaming|music|podcast|social|reader|wallet|store)\b",
            re.I,
        ),
    ),
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = max(0, self._skip - 1)

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self.parts.append(data)


def strip_html(value: str | None) -> str:
    raw = str(value or "")
    if "<" not in raw:
        return clean(raw)
    parser = _TextExtractor()
    parser.feed(raw)
    return clean(" ".join(parser.parts))


def clean(value: Any) -> str:
    return " ".join(str(value or "").replace("\u200d", "").replace("\ufeff", "").split())


def safe_url(base: str, href: str | None) -> str:
    href = str(href or "").strip()
    if not href or href == "#" or re.search(r"[\x00-\x1f\\]", href):
        return ""
    try:
        url = urljoin(base, href) if base else href
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return ""
        return url
    except ValueError:
        return ""


def parse_iso_date(value: Any) -> date | None:
    raw = clean(value)
    if not raw:
        return None
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_timestamp(value: Any) -> datetime | None:
    raw = clean(value)
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(CN) if dt.tzinfo else dt.replace(tzinfo=CN)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return dt.astimezone(CN) if dt.tzinfo else dt.replace(tzinfo=CN)
    except (TypeError, ValueError, IndexError):
        pass
    d = parse_iso_date(raw)
    if d:
        return datetime(d.year, d.month, d.day, tzinfo=CN)
    return None


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def extract_effective_date(text: str, today: date) -> date | None:
    """Extract the most likely shutdown effective date near shutdown wording."""
    if not text:
        return None
    scored: list[tuple[int, int, date]] = []

    def consider(match: re.Match[str], candidate: date | None, bonus: int = 0) -> None:
        if not candidate:
            return
        # Ignore implausibly ancient dates (e.g., product founding years).
        if candidate < today - timedelta(days=365) or candidate > today + timedelta(days=365 * 5):
            return
        window = text[max(0, match.start() - 48) : min(len(text), match.end() + 48)]
        ctx_score = 10 if _SHUTDOWN_CONTEXT_RE.search(window) else 0
        # Penalize launch/founding wording right around the date.
        if re.search(r"上线|发布于|创立于|公测|launched|founded|released", window, re.I):
            ctx_score -= 8
        future_bonus = 3 if candidate >= today else 0
        scored.append((ctx_score + future_bonus + bonus, -match.start(), candidate))

    for m in re.finditer(_CN_FULL_DATE, text):
        consider(m, _safe_date(int(m.group("y")), int(m.group("m")), int(m.group("d"))), bonus=2)
    for m in re.finditer(_ISO_DATE, text):
        consider(m, _safe_date(int(m.group("y")), int(m.group("m")), int(m.group("d"))), bonus=2)
    for m in re.finditer(_EN_MDY_DATE, text, re.I):
        mon = _MONTHS.get(m.group("mon").lower())
        if mon:
            consider(m, _safe_date(int(m.group("y")), mon, int(m.group("d"))), bonus=2)
    for m in re.finditer(_EN_DMY_DATE, text, re.I):
        mon = _MONTHS.get(m.group("mon").lower())
        if mon:
            consider(m, _safe_date(int(m.group("y")), mon, int(m.group("d"))), bonus=2)
    for m in re.finditer(_CN_MD_DATE, text):
        window = text[max(0, m.start() - 18) : min(len(text), m.end() + 24)]
        if not _SHUTDOWN_CONTEXT_RE.search(window):
            continue
        month, day_num = int(m.group("m")), int(m.group("d"))
        cand = _safe_date(today.year, month, day_num)
        if cand and cand < today - timedelta(days=60):
            cand = _safe_date(today.year + 1, month, day_num)
        consider(m, cand, bonus=1)

    if scored:
        scored.sort(reverse=True)
        best_score, _, best_date = scored[0]
        if best_score > 0:
            return best_date

    if _CN_SAME_DAY_RE.search(text) or _EN_SAME_DAY_RE.search(text):
        return today
    return None


def infer_category(text: str, default: str = "other") -> str:
    for cat, pattern in _CATEGORY_RULES:
        if pattern.search(text or ""):
            return cat
    return default


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in elem:
        if _local_tag(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _local_tag(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        rel = (child.attrib.get("rel") or "alternate").lower()
        if href and rel == "alternate":
            return href
        if href and not fallback:
            fallback = href
    return fallback


class ShutdownPage:
    """Normalizes structured registries and news/community feeds into raw shutdown candidates."""

    def __init__(self, url: str, body: str, snapshot: str, *, limit: int = 60):
        self.url = url
        self.body = body
        self.day = date.fromisoformat(snapshot)
        self.limit = limit
        self.rows: dict[str, dict[str, Any]] = {}
        self.stats: Counter[str] = Counter()

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except (ValueError, RecursionError):
            raise ShutdownError("invalid_json", "parse", "响应不是有效 JSON，核对接口和内容类型") from None

    def expect(self, condition: Any, label: str) -> Any:
        if not condition:
            raise ShutdownError("layout_changed", "parse", "核对页面结构或数据源格式", selector=label[:160])
        return condition

    def feed_items(self) -> list[dict[str, str]]:
        """Parse RSS 2.0 or Atom XML without external parser dependencies."""
        try:
            root = ET.fromstring(self.body.lstrip())
        except ET.ParseError:
            raise ShutdownError("invalid_xml", "parse", "RSS/Atom XML 解析失败") from None

        items: list[dict[str, str]] = []
        root_name = _local_tag(root.tag)
        if root_name == "rss" or root_name == "rdf":
            for node in root.iter():
                if _local_tag(node.tag) != "item":
                    continue
                link = _child_text(node, "link", "guid")
                items.append(
                    {
                        "title": clean(_child_text(node, "title")),
                        "url": link,
                        "published": _child_text(node, "pubdate", "published", "date", "updated"),
                        "summary": strip_html(_child_text(node, "encoded", "description", "summary", "content")),
                    }
                )
        elif root_name == "feed":
            for node in root:
                if _local_tag(node.tag) != "entry":
                    continue
                items.append(
                    {
                        "title": clean(_child_text(node, "title")),
                        "url": _atom_link(node) or _child_text(node, "id"),
                        "published": _child_text(node, "published", "updated"),
                        "summary": strip_html(_child_text(node, "content", "summary")),
                    }
                )
        else:
            raise ShutdownError("layout_changed", "parse", "未知的订阅源根节点", selector=root_name[:80])

        self.expect(items, "feed items")
        self.stats["matched"] += len(items)
        return items

    def _store(
        self,
        *,
        title: str,
        url: str,
        content: str,
        published_iso: str | None,
        shutdown_meta: dict[str, Any],
    ) -> bool:
        if len(self.rows) >= self.limit:
            self.stats["capped"] += 1
            return False
        if url in self.rows:
            self.stats["duplicate"] += 1
            return False
        self.rows[url] = {
            "title": title[:260],
            "url": url,
            "content": content[:2400],
            "published": published_iso,
            "shutdown": shutdown_meta,
        }
        self.stats["kept"] += 1
        return True

    def add_registry(
        self,
        *,
        product: str,
        url: str,
        description: str,
        vendor: str = "",
        category: str = "other",
        effective_date: date | None = None,
        announced_date: date | None = None,
        replacement: str = "",
        cause: str = "",
        source_link: str = "",
        past_window_days: int = 3,
        upcoming_window_days: int = 14,
        announced_window_days: int = 2,
    ) -> bool:
        """Keep registry entries closing today, recently closed, announced today, or closing soon."""
        name = clean(product)
        link = safe_url(self.url, url)
        if not name or not link:
            self.stats["missing_fields"] += 1
            return False

        in_effective = effective_date is not None and (
            self.day - timedelta(days=past_window_days)
            <= effective_date
            <= self.day + timedelta(days=upcoming_window_days)
        )
        in_announced = announced_date is not None and (
            self.day - timedelta(days=announced_window_days) <= announced_date <= self.day
        )
        if not (in_effective or in_announced):
            self.stats["out_of_window"] += 1
            return False

        if effective_date == self.day:
            match_reason = "effective_today"
        elif announced_date == self.day:
            match_reason = "announced_today"
        elif effective_date and effective_date > self.day:
            match_reason = "upcoming_window"
        elif effective_date:
            match_reason = "recent_effective"
        else:
            match_reason = "recent_announced"

        countdown = (effective_date - self.day).days if effective_date else None
        desc = clean(description)
        date_parts = []
        if effective_date:
            date_parts.append(f"关停日期: {effective_date.isoformat()}")
        if announced_date:
            date_parts.append(f"宣布日期: {announced_date.isoformat()}")
        if vendor:
            date_parts.append(f"厂商: {clean(vendor)}")
        if cause:
            date_parts.append(f"原因: {clean(cause)}")
        if replacement:
            date_parts.append(f"替代方案: {clean(replacement)}")
        body = " | ".join([part for part in (desc, *date_parts) if part])

        ref_day = announced_date or effective_date or self.day
        published_iso = datetime(ref_day.year, ref_day.month, ref_day.day, tzinfo=CN).isoformat()
        title_suffix = f" ({effective_date.isoformat()})" if effective_date else ""
        title = f"{name} 停服/关停{title_suffix}"

        meta = {
            "product": name,
            "vendor": clean(vendor),
            "category": category or infer_category(f"{name} {desc}"),
            "source_kind": "registry",
            "announced_date": announced_date.isoformat() if announced_date else None,
            "effective_date": effective_date.isoformat() if effective_date else None,
            "countdown_days": countdown,
            "match_reason": match_reason,
            "replacement": clean(replacement),
            "cause": clean(cause),
            "source_link": safe_url(self.url, source_link) or link,
            "verified": False,
        }
        return self._store(
            title=title,
            url=link,
            content=body,
            published_iso=published_iso,
            shutdown_meta=meta,
        )

    def add_signal(
        self,
        *,
        title: str | None,
        url: str | None,
        summary: str | None = "",
        posted: Any = None,
        source_kind: str = "media",
        category_hint: str = "other",
        vendor: str = "",
        max_age_days: int = 3,
    ) -> bool:
        """Filter a news/RSS/community item for permanent product shutdown signals."""
        clean_title = clean(title)
        link = safe_url(self.url, url)
        body = clean(summary)
        if not clean_title or not link:
            self.stats["missing_fields"] += 1
            return False

        combined = f"{clean_title} {body}"
        if NON_PRODUCT_NOISE_RE.search(combined):
            self.stats["noise_filtered"] += 1
            return False
        if not SHUTDOWN_SIGNAL_RE.search(combined):
            self.stats["non_shutdown"] += 1
            return False

        posted_dt = parse_timestamp(posted)
        announced_date = posted_dt.date() if posted_dt else self.day
        effective_date = extract_effective_date(combined, self.day)

        fresh_post = announced_date >= self.day - timedelta(days=max_age_days)
        near_effective = effective_date is not None and (
            self.day - timedelta(days=2) <= effective_date <= self.day + timedelta(days=14)
        )
        if not (fresh_post or near_effective):
            self.stats["stale"] += 1
            return False

        if effective_date == self.day:
            match_reason = "effective_today"
        elif announced_date == self.day:
            match_reason = "announced_today"
        elif effective_date and effective_date > self.day:
            match_reason = "upcoming_window"
        else:
            match_reason = "recent_announced"

        countdown = (effective_date - self.day).days if effective_date else None
        meta = {
            "product": "",
            "vendor": clean(vendor),
            "category": infer_category(combined, default=category_hint),
            "source_kind": source_kind,
            "announced_date": announced_date.isoformat(),
            "effective_date": effective_date.isoformat() if effective_date else None,
            "countdown_days": countdown,
            "match_reason": match_reason,
            "replacement": "",
            "cause": "",
            "source_link": link,
            "verified": False,
        }
        return self._store(
            title=clean_title,
            url=link,
            content=body or clean_title,
            published_iso=posted_dt.isoformat() if posted_dt else None,
            shutdown_meta=meta,
        )

    def finish(self) -> tuple[list[dict[str, Any]], dict[str, int]]:
        return list(self.rows.values()), dict(self.stats)
