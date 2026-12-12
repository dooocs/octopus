HOST = "www.abchina.com"


def parse(page):
    page.headlines(
        r"abchina\.com/cn/personalservices/abcpromotion/National/[^/]+\.html?",
        r"活动|折|满|积分|立减|返|优惠|领|礼|补贴|特惠",
        selector=".details_rightC a[href]",
        date_selector=".details_rightD",
    )
