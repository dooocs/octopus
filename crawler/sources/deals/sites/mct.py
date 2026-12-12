from ..page import CIVIC

HOST = "www.mct.gov.cn"


def parse(page):
    page.headlines(
        r"mct\.gov\.cn/whzx/qgwhxxlb/[^/]+/\d{6}/t\d+_\d+\.htm",
        CIVIC + r"|景区联票|文旅优惠|文旅券|半价游|惠民游",
    )
