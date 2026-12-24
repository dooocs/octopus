from ..page import parse_iso_date

HOST = "killedbyai.net"
ENDPOINT = "https://killedbyai.net/graveyard.json"
ATTEMPTS = 2

_TYPE_MAP = {
    "app": "ai_saas",
    "model": "ai_saas",
    "service": "ai_saas",
    "startup": "ai_saas",
    "hardware": "hardware",
}


def parse(page):
    rows = page.json()
    page.expect(isinstance(rows, list), "killedbyai graveyard[]")
    page.stats["matched"] += len(rows)
    for item in rows:
        if not isinstance(item, dict):
            page.stats["invalid"] += 1
            continue
        slug = str(item.get("slug") or "").strip()
        canonical = f"https://killedbyai.net/dead/{slug}/" if slug else (item.get("link") or "")
        page.add_registry(
            product=item.get("name") or "",
            url=canonical,
            description=item.get("description") or "",
            vendor=item.get("killedBy") or "",
            category=_TYPE_MAP.get(str(item.get("type") or "").lower(), "ai_saas"),
            effective_date=parse_iso_date(item.get("dateClose")),
            announced_date=parse_iso_date(item.get("dateAdded")),
            replacement=item.get("replacement") or "",
            cause=item.get("causeOfDeath") or item.get("deathType") or "",
            source_link=item.get("link") or canonical,
        )
