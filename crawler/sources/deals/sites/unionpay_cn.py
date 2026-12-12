from ..page import clean, text

HOST = "www.cup.com.cn"


def parse(page):
    # The generic 云闪付 download link and brand logos are not campaigns.
    selector = ".device-pc .mainBox, .marketingPromotions .activity-item"
    blocks = page.soup.select(selector) or [
        a.parent for a in page.soup.select("a[href*='/newInfo/'], a[href*='/newInfo-nosub/']")
    ]
    for block in page.expect(blocks, selector):
        for a in block.select("a[href]"):
            page.add(
                a.get("title") or clean(a),
                a["href"],
                text(block, ".contentBox p"),
                kind="lead",
                require=r"满\d+|立减|送券|低至|随机减|折扣|免单|红包|\d折",
            )
