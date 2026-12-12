HOST = "www.psbc.com"


def parse(page):
    page.headlines(
        r"psbc\.com/cn/grfw/xyk/tyhd/[^/]+/\d{6}/t\d+_\d+\.html",
        r"活动|礼|赠|享|立减|折|券|返|抵现|减|优惠|元|积分",
    )
