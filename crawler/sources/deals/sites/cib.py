HOST = "creditcard.cib.com.cn"


def parse(page):
    page.headlines(
        r"cib\.com\.cn/promotion/national/[\w-]+\.html?",
        r"活动|立减|领|支付|返|优惠|特惠|积分|折",
        selector="ul.list a[href]",
        date_selector="span, time",
    )
