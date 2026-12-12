from ..page import clean, text

HOST = "mergeek.com"


def parse(page):
    for card in page.cards(
        "article.daily-lead-story, a.daily-free-pick, a.discount-product-card-link, a.daily-claim-card"
    ):
        a = card if card.name == "a" else card.select_one("h2 a[href]")
        if not a:
            page.stats["invalid"] += 1
            continue
        label = text(card, ".daily-free-pick-status, .daily-product-category, .daily-lead-price small")
        page.add(
            text(card, "h2, h3, h4, .daily-claim-title, .daily-claim-name"),
            a["href"].split("?from=")[0],
            clean(card)[:550],
            original=text(card, "del"),
            price=text(card, ".daily-lead-price strong"),
            benefit=label,
            require=r"限免|免费|优惠|兑换码|折扣|省\s*¥|立减|会员价",
        )
