from ..page import DEAL

HOST = "linux.do"


def parse(page):
    page.headlines(
        r"linux\.do/t/(?:[^/?#]+/)?\d+",
        DEAL.pattern + r"|试用|送码|送.*额度|公益|赠码",
        selector="a.title[href], a[href*='/t/']",
        date_selector="time",
    )
