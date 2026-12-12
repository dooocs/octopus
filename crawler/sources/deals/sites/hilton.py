from ..page import text

HOST = "www.hilton.com"


def parse(page):
    for card in page.cards("#offers-dynamic-grid .group"):
        a = card.select_one("a[href]")
        page.add(
            text(card, "h3"),
            a and a["href"].split("?cid=")[0],
            text(card, "p"),
            kind="hotel",
            require=r"折|积分|立省|优惠|省下|免费|入住|折扣|%|送一晚|奖励",
        )
