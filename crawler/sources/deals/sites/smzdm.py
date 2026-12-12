import re
from urllib.parse import urlsplit

from ..page import clean, safe_url, text

HOST = "www.smzdm.com"
PRODUCT = re.compile(r"^/p/\d+/?$")


def parse(page):
    # Match the product card, never the comment link or an isolated price.
    links = page.cards("a[href*='smzdm.com/p/'], a[href^='/p/']")
    for a in links:
        url = urlsplit(safe_url(page.url, a["href"]))
        if url.hostname not in (HOST, "smzdm.com") or not PRODUCT.fullmatch(url.path):
            page.stats["invalid"] += 1
            continue
        if url.fragment or re.fullmatch(r"(?:评论数?|去看看|查看详情|阅读全文)\s*\d*", clean(a)):
            page.stats["invalid"] += 1
            continue
        card = a if a.select_one("h2, h3, h4") else a.find_parent(["article", "li"]) or a
        title = text(card, "h2, h3, h4, .feed-block-title, .itemName") or a.get("title") or clean(a)
        price = text(card, ".z-highlight, .price, [class*='price'], [class*='Price']")
        summary = text(card, "p, .feed-block-descripe, [class*='desc']")
        money = re.search(r"(?:[¥￥]\s*[\d,.]+|[\d,.]+\s*元)", price or summary or title)
        if not (money or re.search(r"立减|满\d+减|领券|免单|折扣|限免", title + summary)):
            page.stats["irrelevant"] += 1
            continue
        page.add(
            title,
            url._replace(query="", fragment="").geturl(),
            summary,
            price=money[0] if money else "",
            merchant=text(card, ".feed-block-extras a, .mall"),
            posted=text(card, "time"),
        )
