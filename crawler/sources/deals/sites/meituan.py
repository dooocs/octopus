from ..page import RANGE, clean, text

HOST = "source.meituan.com"


def parse(page):
    for card in page.cards("article.geo-card"):
        link = card.select_one("h3 a[href]")
        summary = text(card, "p")
        details = text(card, ".geo-list")
        span = RANGE.search(details)
        area = next(
            (clean(t).split("：")[-1].strip() for t in card.select("li") if "覆盖范围" in clean(t)), ""
        )
        page.add(
            link,
            link and link.get("href"),
            summary + " " + details,
            start=span[1] if span else "",
            end=span[2] if span else "",
            region=area,
            require=r"满\d|折扣|\d折|免单|券|立减|红包|补贴|抽奖|特价|优惠|免费|减\d",
        )
