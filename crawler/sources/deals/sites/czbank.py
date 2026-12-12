HOST = "www.czbank.com"


def parse(page):
    page.headlines(
        r"czbank\.com/cn/personal/credit_card/card_home/card_dynamics/\d{6}/t\d+_\d+\.shtml",
        r"信用卡活动|立减|积分|返现|优惠|特惠",
        selector="p.tit a[href]",
        date_selector="time, .time, .date",
    )
