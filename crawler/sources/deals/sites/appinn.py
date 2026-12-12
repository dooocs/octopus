from ..page import clean, text

HOST = "www.appinn.com"


def parse(page):
    for card in page.cards("article"):
        link = card.select_one("h2.post-title a[href], .entry-title a[href]")
        page.add(
            clean(link),
            link and link["href"],
            text(card, ".post-excerpt, .entry-summary")[:400],
            kind="lead",
            require=r"限时免费|限免|免费领|赠送|兑换码|免费激活|折扣|(?:优惠|激活)码|限时优惠|正版免费",
        )
