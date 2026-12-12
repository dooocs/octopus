from ..page import text

HOST = "free.aliyun.com"


def parse(page):
    for box in page.cards(".more-servicese-card-container, .more-servicese-card-link"):
        title = text(box, ".more-servicese-card-title")
        if "免费试用" not in title:
            page.stats["irrelevant"] += 1
            continue
        page.add(
            title,
            box.get("href") or page.url,
            text(box, ".more-servicese-card-des"),
            kind="trial",
            conditions=text(page.soup, ".ace-trial-common-problem-card")[:180],
        )
