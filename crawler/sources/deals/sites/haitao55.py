from ..page import DEAL, clean, text

HOST = "www.55haitao.com"


def parse(page):
    for a in page.cards("a[href*='/deals/'][href*='.html']"):
        box = a.find_parent(["article", "li"]) or a
        title = text(box, "h2, h3, .title") or a.get("title") or clean(a)
        page.add(
            title,
            a["href"],
            clean(box)[:500],
            price=text(box, ".price, .deal-price"),
            require=DEAL.pattern + r"|OFF\b|折扣|折上|优惠码|促销",
        )
