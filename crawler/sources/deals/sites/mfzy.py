from ..page import DEAL, clean

HOST = "mfzy.org"
READ_TIMEOUT = 22


def parse(page):
    for card in page.cards("li.article-list:not(.top)"):
        a = card.select_one("p.title a[href*='source='], p.title a[href*='id=']")
        when = card.select_one("time[datetime]")
        page.add(
            clean(a), a and a["href"], posted=when and when["datetime"], require=DEAL.pattern, kind="lead"
        )
