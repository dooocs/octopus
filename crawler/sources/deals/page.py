"""Pure parsing helpers. No client, DB or other site imports."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from functools import cached_property
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from . import DealError

CN = ZoneInfo("Asia/Shanghai")
MONEY = r"(?:[¥￥$]\s*\d|\d+(?:\.\d+)?\s*(?:元|折|美元|块钱)|满\s*\d+\s*减\s*\d+)"
DEAL = re.compile(
    MONEY
    + r"|满减|限免|免单|免票|免费领|打折|优惠券|立减|券后|红包|折扣码|兑换码|消费券|买一送|买一赠|限时免费|返现|免邮|白嫖|赠送|领取.{0,6}(?:积分|话费|会员)|补贴|好价|低至|福利|秒杀|减免|首单|折上折"
)
CIVIC = r"消费券|惠民券|代金券|票根|免票|免门票|门票.{0,8}(?:免费|折扣|减免)|免费(?:开放|参观|入园|游览|预约|停车|乘坐|景区|观展|领取|观影)|(?:场馆|景区|博物馆|公园|乘车|地铁|公交|展览).{0,10}(?:免费|半价|优惠)|以旧换新|购车补贴|数码补贴|购置补贴|立减|消费补贴"
RANGE = re.compile(
    r"(\d{4}[-./年]\d{1,2}[-./月]\d{1,2})日?\s*(?:至|到|~|—|–|－|-)\s*(\d{4}[-./年]\d{1,2}[-./月]\d{1,2})"
)
DISCOUNT = re.compile(
    r"满\s*(\d+(?:\.\d+)?)\s*元?\s*(最高|随机|至多|最多|可)?\s*(?:立减|减|返|[-－])\s*(\d+(?:\.\d+)?)\s*元?"
)


def clean(value) -> str:
    if hasattr(value, "get_text"):
        value = value.get_text(" ", strip=True)
    return " ".join(str(value or "").replace("\u200d", "").split())


def text(card, selector) -> str:
    return clean(card.select_one(selector))


def safe_url(base, href):
    href = str(href or "").strip()
    if not href or href == "#" or re.search(r"[\x00-\x1f\\]", href):
        return ""
    try:
        url = urljoin(base, href)
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return ""
        return url
    except ValueError:
        return ""


def as_day(value, today: date) -> date | None:
    if not value:
        return None
    match = re.search(r"(?:(\d{4})[-./年])?(\d{1,2})[-./月](\d{1,2})", str(value))
    if not match:
        return None
    y, m, d = match.groups()
    try:
        return date(int(y or today.year), int(m), int(d))
    except ValueError:
        return None


def published(value, today):
    value = clean(value)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        day = as_day(value, today)
        if not day:
            return None
        if not re.search(r"\d{4}[-./年]", value) and day > today + timedelta(days=1):
            try:
                day = day.replace(year=today.year - 1)
            except ValueError:
                return None
        clock = re.search(r"([01]?\d|2[0-3]):([0-5]\d)", value)
        dt = datetime(day.year, day.month, day.day, *map(int, clock.groups() if clock else []))
    return (dt if dt.tzinfo else dt.replace(tzinfo=CN)).isoformat()


class Page:
    def __init__(self, url: str, body: str, snapshot: str, *, limit: int = 50):
        self.url = url
        self.body = body
        self.day = date.fromisoformat(snapshot)
        self.limit = limit
        self.rows = {}
        self.stats = Counter()

    @cached_property
    def soup(self):
        return BeautifulSoup(self.body, "lxml")

    def json(self):
        try:
            return json.loads(self.body)
        except (ValueError, RecursionError):
            raise DealError("invalid_json", "parse", "响应不是有效 JSON，核对接口和内容类型") from None

    def expect(self, matches, selector):
        if not matches:
            raise DealError(
                "layout_changed", "parse", "核对页面结构、响应格式或前端动态加载", selector=selector[:170]
            )
        self.stats["matched"] += len(matches) if not isinstance(matches, bool) else 1
        return matches

    def cards(self, selector):
        return self.expect(self.soup.select(selector), selector)

    def add(
        self,
        title,
        href,
        description="",
        *,
        kind="offer",
        price="",
        original="",
        benefit="",
        conditions="",
        start="",
        end="",
        posted="",
        require=None,
        **details,
    ):
        title = clean(title).strip(" ·•")
        url = safe_url(self.url, href)
        if (
            not url
            or not title
            or re.fullmatch(
                r"(?:查看详情|去购买|去看看|评论数?\s*\d*|\d+\s*评论|[¥￥$]?\s*[\d,.]+元?)", title
            )
        ):
            self.stats["invalid"] += 1
            return
        body = clean(description)
        sample = " ".join([title, body, clean(price), clean(benefit)])
        if require is not None and not re.search(require, sample, re.IGNORECASE):
            self.stats["irrelevant"] += 1
            return
        if re.search(r"活动已结束|已过期|已失效|已售罄|已抢光|已领完|状态[：:]\s*已结束", sample):
            self.stats["expired"] += 1
            return
        start_day, end_day = as_day(start, self.day), as_day(end, self.day)
        now = datetime.now(CN)
        if self.day == now.date():
            if details.get("expires_at") and datetime.fromisoformat(details["expires_at"]) <= now:
                self.stats["expired"] += 1
                return
            if details.get("starts_at") and datetime.fromisoformat(details["starts_at"]) > now:
                self.stats["upcoming"] += 1
                return
        if end_day and end_day < self.day:
            self.stats["expired"] += 1
            return
        if start_day and start_day > self.day:
            self.stats["upcoming"] += 1
            return
        if url in self.rows:
            self.stats["duplicates"] += 1
            return
        if len(self.rows) >= self.limit:
            self.stats["over_limit"] += 1
            return
        fields = dict(
            kind=kind,
            price_text=clean(price),
            original_price_text=clean(original),
            benefit=clean(benefit),
            conditions=clean(conditions),
            starts_on=start_day and start_day.isoformat(),
            ends_on=end_day and end_day.isoformat(),
            **details,
        )
        match = DISCOUNT.search(sample)
        if match:
            fields["threshold_text"] = match[1]
            fields["discount_text"] = match[0].strip()
            if not re.search(
                r"最高|至多|最多|随机|返|[-－]", sample[max(0, match.start() - 4) : match.end()]
            ) and not re.match(r"\s*(?:到|至|[-~—])\s*\d", sample[match.end() :]):
                fields["reduction_text"] = match[3]
        fields = {k: v[:1200] if isinstance(v, str) else v for k, v in fields.items() if v}
        # The observations are candidates. Only the downstream verifier can confirm
        # account eligibility, remaining stock or a checkout price.
        fields["verified"] = False
        content = [title]
        for value in [body, fields.get("price_text"), fields.get("benefit"), fields.get("conditions")]:
            if value and value not in " ".join(content):
                content.append(value)
        self.rows[url] = dict(
            url=url,
            title=title[:300],
            content="\n".join(content)[:3000],
            published=published(posted, self.day),
            deal=fields,
        )

    def headlines(self, pattern, require, *, selector="a[href]", date_selector="", kind="lead"):
        """Match article URLs first, then apply this site's offer vocabulary."""
        anchors = [
            a
            for a in self.soup.select(selector)
            if re.search(pattern, safe_url(self.url, a.get("href")), re.I) and clean(a)
        ]
        for a in self.expect(anchors, pattern):
            box = a.find_parent(["li", "dl", "tr", "article"]) or a.parent
            when = text(box, date_selector) if date_selector else ""
            self.add(a.get("title") or clean(a), a.get("href"), require=require, posted=when, kind=kind)

    def finish(self):
        if not self.stats["matched"]:
            raise DealError("layout_changed", "parse", "没有识别到该站的内容结构")
        if (
            not self.rows
            and self.stats["invalid"]
            and not any(self.stats[k] for k in ("irrelevant", "expired", "upcoming"))
        ):
            raise DealError("missing_fields", "parse", "仅匹配到缺少标题或链接的卡片")
        self.stats["accepted"] = len(self.rows)
        return list(self.rows.values()), dict(self.stats)
