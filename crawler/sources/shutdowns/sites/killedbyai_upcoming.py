from ..page import parse_iso_date

HOST = "killedbyai.net"
ENDPOINT = "https://killedbyai.net/coming-soon.json"
ATTEMPTS = 2


def parse(page):
    rows = page.json()
    page.expect(isinstance(rows, list), "killedbyai coming-soon[]")
    page.stats["matched"] += len(rows)
    for item in rows:
        if not isinstance(item, dict):
            page.stats["invalid"] += 1
            continue
        slug = str(item.get("graveyardSlug") or "").strip()
        canonical = (
            item.get("link")
            or (f"https://killedbyai.net/dead/{slug}/" if slug else "")
        )
        page.add_registry(
            product=item.get("name") or "",
            url=canonical,
            description=item.get("description") or "",
            vendor=item.get("killedBy") or "",
            category="ai_saas",
            effective_date=parse_iso_date(item.get("dateShutdown")),
            announced_date=parse_iso_date(item.get("dateAnnounced")),
            replacement=item.get("replacement") or "",
            cause="scheduled-sunset",
            source_link=item.get("link") or canonical,
        )
