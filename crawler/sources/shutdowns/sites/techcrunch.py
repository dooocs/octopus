HOST = "techcrunch.com"
ENDPOINT = "https://techcrunch.com/feed/"
ATTEMPTS = 2


def parse(page):
    for item in page.feed_items():
        page.add_signal(
            title=item["title"],
            url=item["url"],
            summary=item["summary"],
            posted=item["published"],
            source_kind="media",
            category_hint="ai_saas",
        )
