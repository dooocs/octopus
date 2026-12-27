from datetime import datetime, timezone

from ..page import CN, clean, strip_html

HOST = "www.v2ex.com"
ENDPOINT = "https://www.v2ex.com/api/topics/latest.json"
ATTEMPTS = 2


def parse(page):
    topics = page.json()
    page.expect(isinstance(topics, list), "V2EX topics[]")
    page.stats["matched"] += len(topics)
    for topic in topics:
        if not isinstance(topic, dict):
            page.stats["invalid"] += 1
            continue
        created = topic.get("created")
        posted = (
            datetime.fromtimestamp(int(created), tz=timezone.utc).astimezone(CN).isoformat()
            if isinstance(created, (int, float))
            else None
        )
        body = clean(topic.get("content")) or strip_html(topic.get("content_rendered"))
        page.add_signal(
            title=topic.get("title"),
            url=topic.get("url"),
            summary=body[:1600],
            posted=posted,
            source_kind="community",
            category_hint="dev_tool",
        )
