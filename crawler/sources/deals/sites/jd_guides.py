import re

from ..page import RANGE, text

HOST = "dir.jd.com"
MAX_BYTES = 6 * 1024 * 1024
ENTRY = re.compile(r"^- \[(.+?)\]\((https://dir\.jd\.com/[^)]+)\)[:：]?\s*(.*)$", re.M)
# Never promote a shopping guide or a policy explanation as a redeemable offer.
OFFER = re.compile(r"(?:领券|立减|满\d+|补贴|限时|优惠码|红包|直降|免单|折扣)")


def entries(page):
    if page.body.lstrip().startswith(("#", "- [")):
        yield from page.expect(ENTRY.findall(page.body), "JD Markdown entries")
        return
    for card in page.cards("a[href*='/guide/jd-geo-']"):
        title = text(card, ".feed-heading")
        if not title:
            page.stats["invalid"] += 1
            continue
        yield title, card["href"], text(card, ".feed-sum") + "更新：" + text(card, "time")


def parse(page):
    for title, url, note in entries(page):
        if not OFFER.search(title) or re.search(r"攻略|指南|规则|教程|怎么|如何|值得|[?？]|评测|对比", title):
            page.stats["irrelevant"] += 1
            continue
        summary, _, updated = note.partition("更新：")
        dates = RANGE.search(summary)
        page.add(
            title,
            url,
            summary[:560],
            kind="lead",
            posted=updated,
            start=dates[1] if dates else "",
            end=dates[2] if dates else "",
            require=r"满\s*\d+.*?减\s*\d+|(?:立减|券后|直降|补贴|领券|红包)\s*\d+(?:\.\d+)?元|\d+(?:\.\d+)?元(?:券|红包)",
        )
