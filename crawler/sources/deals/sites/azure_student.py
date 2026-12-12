from ..page import clean, text

HOST = "www.microsoft.com"


def parse(page):
    for card in page.cards("main .block-feature"):
        name = text(card, "h3")
        body = clean(card)
        if "学生" in body and "Azure" in body:
            page.add(name, page.url, body[:750], kind="education", require=r"美元|USD|免费额度|信用额度")
        else:
            page.stats["irrelevant"] += 1
