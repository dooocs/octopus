from ..page import clean

HOST = "education.github.com"


def parse(page):
    for card in page.cards(".pack-offer-card"):
        heading = card.select_one("h3[id]")
        offer = " ".join(clean(p) for p in card.select("h5 + p"))
        if not offer or not heading:
            page.stats["invalid"] += 1
            continue
        page.add(
            heading, "#" + heading["id"], offer, kind="education", conditions="GitHub Student Developer Pack"
        )
