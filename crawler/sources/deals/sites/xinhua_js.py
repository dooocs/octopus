from ..page import CIVIC

HOST = "js.news.cn"


def parse(page):
    page.headlines(
        r"js\.news\.cn/\d{8}/[a-z0-9]+/c\.html",
        CIVIC + r"|江苏惠民|折扣券|购车券|观赛福利",
    )
