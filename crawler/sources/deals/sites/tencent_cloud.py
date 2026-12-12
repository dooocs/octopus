from hashlib import sha256

from ..page import clean, text

HOST = "cloud.tencent.com"


def parse(page):
    for card in page.cards(".uno3-scene-card2"):
        title = text(card, ".uno3-scene-card2__title")
        audience = text(card, ".uno3-scene-card2__tag")
        size = text(card, ".uno3-scene-card2__size")
        duration = text(card, ".uno3-scene-card2__time")
        # Product cards share a landing page. A fragment keeps their identities
        # distinct without inventing a new request path.
        key = sha256("|".join((title, audience, size, duration)).encode()).hexdigest()[:16]
        page.add(
            title,
            page.url + "#trial-" + key,
            clean(card)[:650],
            kind="trial",
            benefit=duration,
            conditions=audience,
            variant=size,
            require=r"试用|免费体验",
        )
