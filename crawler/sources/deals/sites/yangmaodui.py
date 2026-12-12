import re

from ..page import text

HOST = "yangmaodui.com"


def parse(page):
    for card in page.cards("a.card[href*='/wool/']"):
        meta = text(card, ".meta .s")
        deadline = re.search(r"(\d{1,2}月\d{1,2}日(?:\s*\d{1,2}:\d{2})?)\s*截止", meta)
        page.add(
            text(card, ".meta .t") or text(card, ".ttl"),
            card["href"],
            meta,
            price=text(card, ".price b"),
            benefit=text(card, ".price small"),
            end=deadline[1] if deadline else "",
            deadline_text=deadline[1] if deadline else "",
            kind="roundup" if "清单羊" in meta else "offer",
        )
