from ..page import text

HOST = "freebies.indiegala.com"


def parse(page):
    for card in page.cards(".products-col-inner"):
        a = card.select_one("a.fit-click[href]")
        if text(card, ".product-get-btn").lower() not in {"get", "claim", "free"}:
            page.stats["irrelevant"] += 1
            continue
        page.add(text(card, ".product-title"), a and a["href"], benefit="IndieGala Freebies", kind="giveaway")
