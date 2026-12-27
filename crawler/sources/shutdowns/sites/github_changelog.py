HOST = "github.blog"
ENDPOINT = "https://github.blog/changelog/feed/"
ATTEMPTS = 2


def parse(page):
    for item in page.feed_items():
        page.add_signal(
            title=item["title"],
            url=item["url"],
            summary=item["summary"],
            posted=item["published"],
            source_kind="official",
            category_hint="dev_tool",
            vendor="GitHub",
        )
