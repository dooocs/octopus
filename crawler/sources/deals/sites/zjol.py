from ..page import CIVIC

HOST = "zjnews.zjol.com.cn"


def parse(page):
    page.headlines(
        r"zjnews\.zjol\.com\.cn/zjnews/(?:[\w-]+/)*\d{6}/t\d+_\d+\.shtml",
        CIVIC + r"|门票半价|景区惠民|文旅补贴|免费游",
        selector=".listLi a[href]",
        date_selector="span",
    )
