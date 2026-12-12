from ..page import CIVIC

HOST = "www.beijing.gov.cn"


def parse(page):
    page.headlines(
        r"beijing\.gov\.cn/fuwu/bmfw/sy/jrts/\d{6}/t\d+_\d+\.html",
        CIVIC + r"|公众开放日|景区半价|文博惠民|优惠票",
    )
