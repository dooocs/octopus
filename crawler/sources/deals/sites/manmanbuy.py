from ..page import clean, text

HOST = "cu.manmanbuy.com"
ATTEMPTS = 2


def parse(page):
    # The title and the price are separate sibling links, frequently relative.
    listings = page.soup.select("li.item")
    ranking = page.soup.select(".zhekou-rank-box li")
    for card in page.expect(listings + ranking, "li.item, .zhekou-rank-box li"):
        title = card.select_one("a.itemTitle[href*='discuxiao_'], .tit a[href*='discuxiao_']")
        price = text(card, "a.itemSubTitle, .subtit")
        if not price:
            page.stats["invalid"] += 1
            continue
        mall = text(card, ".mall")
        page.add(
            clean(title),
            title and title.get("href"),
            " ".join((price, mall)),
            price=price,
            posted=text(card, ".time"),
            merchant=mall,
        )
