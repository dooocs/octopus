HOST = "finance3.ccb.com"


def parse(page):
    page.headlines(
        r"ccb\.com/chn/\d{4}-\d{2}/\d{2}/article_\d+\.shtml",
        r"信用卡|龙卡|立减|优惠|返现|满减|消费券",
        selector="ul.list a[href]",
        date_selector="span, time",
    )
