from ..page import text

HOST = "www.ihg.com"


def parse(page):
    for card in page.cards(".cmp-teaser"):
        a = card.select_one("a.cmp-teaser__action-link[href], a[href*='/deals/']")
        if a:
            page.add(
                text(card, ".cmp-teaser__title, h2, h3"),
                a["href"].split("?cm_sp=")[0],
                text(card, ".cmp-teaser__description, .cmp-teaser__content"),
                kind="hotel",
                require=r"优惠|奖励|折扣|赚取|节省|免费|会员专享|立享|积分加现金",
            )
