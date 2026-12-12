from ..page import CIVIC

HOST = "hznews.hangzhou.com.cn"


def parse(page):
    page.headlines(
        r"hznews\.hangzhou\.com\.cn/chengshi/content/\d{4}-\d+/\d+/content_\d+\.htm",
        CIVIC + r"|文旅年卡|惠民补贴|西湖免|公交优惠|地铁优惠|免费游",
        selector="ul.list a[href]",
        date_selector="span, time",
    )
