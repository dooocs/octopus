import re

from ..page import RANGE, clean, text

HOST = "activity.huaweicloud.com"


def parse(page):
    selector = "[class*='product-item'], [class*='product-card'], [class*='free-card'], .pro-item"
    cards = page.soup.select(selector)
    if not cards:
        cards = [
            a.parent
            for a in page.soup.select("a[href*='huaweicloud.com/product/'], a[href*='huaweicloud.com/free']")
        ]
    for card in page.expect(cards, selector):
        label = text(card, "h3, h4, .name, [class*='product-name'], [class*='title']") or text(
            card, "a[href*='/product/']"
        )
        body = clean(card)
        link = card.select_one("a[href]")
        span = RANGE.search(body)
        if not span:
            span = re.search(r"截止(?:日期|时间)?[：:\s]*(\d{4}[-./年]\d+[-./月]\d+)", body)
            start, end = "", span[1] if span else ""
        else:
            start, end = span[1], span[2]
        page.add(
            label,
            link["href"] if link else page.url,
            body[:600],
            start=start,
            end=end,
            kind="trial",
            require=r"免费|试用|体验|限免|零元|0元",
        )
