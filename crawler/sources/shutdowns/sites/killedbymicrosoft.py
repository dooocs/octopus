from ..page import parse_iso_date

HOST = "raw.githubusercontent.com"
ENDPOINT = "https://raw.githubusercontent.com/fabianoriccardi/killed-by-microsoft/master/graveyard.json"
ATTEMPTS = 2

_TYPE_MAP = {
    "app": "consumer_app",
    "service": "big_tech",
    "os": "big_tech",
    "hardware": "hardware",
}


def parse(page):
    rows = page.json()
    page.expect(isinstance(rows, list), "killed-by-microsoft graveyard[]")
    page.stats["matched"] += len(rows)
    for item in rows:
        if not isinstance(item, dict):
            page.stats["invalid"] += 1
            continue
        page.add_registry(
            product=item.get("name") or "",
            url=item.get("link") or "",
            description=item.get("description") or "",
            vendor="Microsoft",
            category=_TYPE_MAP.get(str(item.get("type") or "").lower(), "big_tech"),
            effective_date=parse_iso_date(item.get("dateClose")),
            announced_date=None,
            cause="discontinued-by-microsoft",
            source_link=item.get("link") or "",
        )
