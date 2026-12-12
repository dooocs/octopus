import re

from ..page import clean, text

HOST = "www.apple.com.cn"


def parse(page):
    for a in page.cards(".rf-ccard a[href*='/shop/buy-']"):
        desc = clean(a)
        amount = re.search(r"RMB\s*[\d,]+(?:\.\d+)?\s*起?", desc)
        if not amount or "教育优惠价" not in desc:
            page.stats["irrelevant"] += 1
            continue
        page.add(
            text(a, ".rf-ccard-content-header, h3"),
            a["href"],
            desc,
            kind="education",
            price=amount[0],
            conditions="教育优惠价",
        )
