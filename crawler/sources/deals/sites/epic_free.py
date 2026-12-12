from datetime import datetime
from urllib.parse import quote

from ..page import CN

HOST = "store.epicgames.com"
# Public promotions feed referenced by the storefront. The HTML carousel also
# contains permanently free games, demos and upcoming promotions.
ENDPOINT = (
    "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions"
    "?locale=zh-CN&country=CN&allowCountries=CN"
)


def parse(page):
    data = page.json()
    elements = data["data"]["Catalog"]["searchStore"]["elements"]
    page.expect(isinstance(elements, list), "Catalog.searchStore.elements[]")
    for game in elements:
        if not isinstance(game, dict):
            page.stats["invalid"] += 1
            continue
        promo = game.get("promotions") or {}
        blocks = promo.get("promotionalOffers") or []
        if not blocks:
            page.stats["upcoming" if promo.get("upcomingPromotionalOffers") else "irrelevant"] += 1
            continue
        price = game.get("price", {}).get("totalPrice", {})
        if price.get("discountPrice") != 0 or not price.get("originalPrice"):
            page.stats["irrelevant"] += 1
            continue
        mappings = game.get("catalogNs", {}).get("mappings") or game.get("offerMappings") or []
        slug = next((m.get("pageSlug") for m in mappings if m.get("pageSlug")), game.get("productSlug"))
        if not slug or slug == "[]":
            page.stats["invalid"] += 1
            continue
        url = "https://store.epicgames.com/zh-CN/p/" + quote(slug)
        for block in blocks:
            for offer in block["promotionalOffers"]:
                if offer.get("discountSetting", {}).get("discountPercentage") != 0:
                    continue
                start = datetime.fromisoformat(offer["startDate"]).astimezone(CN)
                end = datetime.fromisoformat(offer["endDate"]).astimezone(CN)
                page.add(
                    game.get("title"),
                    url,
                    game.get("description"),
                    kind="giveaway",
                    original=price.get("fmtPrice", {}).get("originalPrice"),
                    benefit="限时免费",
                    start=start.date(),
                    end=end.date(),
                    starts_at=start.isoformat(),
                    expires_at=end.isoformat(),
                    region="CN",
                )
