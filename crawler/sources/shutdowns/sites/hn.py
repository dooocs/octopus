from ..page import strip_html

HOST = "hn.algolia.com"
ENDPOINTS = (
    "https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=60&query=shutting+down",
    "https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=60&query=discontinued",
    "https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=60&query=sunsetting",
)
ATTEMPTS = 2


def parse(page):
    payload = page.json()
    hits = payload.get("hits") if isinstance(payload, dict) else None
    page.expect(isinstance(hits, list), "Algolia hits[]")
    page.stats["matched"] += len(hits)
    for hit in hits:
        if not isinstance(hit, dict):
            page.stats["invalid"] += 1
            continue
        oid = str(hit.get("objectID") or "").strip()
        hn_link = f"https://news.ycombinator.com/item?id={oid}" if oid else ""
        url = hit.get("url") or hn_link
        summary = strip_html(hit.get("story_text") or "")
        if not summary:
            summary = f"Hacker News discussion ({hit.get('points') or 0} points): {hit.get('title') or ''}"
        page.add_signal(
            title=hit.get("title"),
            url=url,
            summary=summary,
            posted=hit.get("created_at"),
            source_kind="community",
            category_hint="ai_saas",
        )
