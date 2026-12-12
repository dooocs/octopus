from ..page import clean, text

HOST = "zw.applecompare.com"


def parse(page):
    for a in page.cards("h3 a[href*='/free/app/']"):
        box = a.find_parent(class_="group") or a.parent.parent
        detail = clean(box)
        label = "内购限免" if "内购限免" in detail else text(box, ".items-baseline span:last-child")
        page.add(
            clean(a),
            a["href"],
            detail,
            original=text(box, ".line-through"),
            benefit=label,
            require=r"免费|限免|减免|降价",
            region="CN",
        )
