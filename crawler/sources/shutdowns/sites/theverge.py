HOST = "www.theverge.com"
ENDPOINT = "https://www.theverge.com/rss/index.xml"
ATTEMPTS = 2


def parse(page):
    for item in page.feed_items():
        page.add_signal(
            title=item["title"],
            url=item["url"],
            summary=item["summary"],
            posted=item["published"],
            source_kind="media",
            category_hint="consumer_app",
        )
