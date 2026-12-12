from bs4 import BeautifulSoup

from ..page import clean

HOST = "www.v2ex.com"
ENDPOINT = "https://www.v2ex.com/feed/deals.json"


def parse(page):
    feed = page.json()
    page.expect(isinstance(feed, dict) and isinstance(feed.get("items"), list), "JSON Feed items[]")
    for item in feed["items"]:
        if not isinstance(item, dict):
            page.stats["invalid"] += 1
            continue
        body = item.get("content_text") or clean(BeautifulSoup(item.get("content_html") or "", "lxml"))
        page.add(
            item.get("title"),
            item.get("url"),
            body[:1200],
            kind="community",
            posted=item.get("date_published"),
        )
