import re

from ..page import clean, text

HOST = "isunfox.cn"


def parse(page):
    for card in page.cards("article[id^='sku-']"):
        label = text(card, "p.truncate")
        desc = clean(card)
        if "占位" in desc:
            page.stats["irrelevant"] += 1
            continue
        link = card.select_one("a[href^='/deals/']")
        price = re.search(r"¥\s*[\d.]+\s*/\s*\d+\s*个月", desc)
        page.add(
            label or text(card, "h3"),
            link and link["href"],
            desc,
            kind="price_reference",
            price=price[0] if price else "",
            conditions=text(card, "h3"),
            require=r"¥\s*\d",
        )
