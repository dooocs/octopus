from ..page import DEAL

HOST = "www.hxm5.com"


def parse(page):
    # Some responses contain no threads, only the client application shell.
    page.headlines(
        r"hxm5\.com/t/[^/?#]+", DEAL.pattern + "|话费|抢券|口令|京豆|免单", date_selector="time, .time"
    )
