HOST = "m.unionpayintl.com"


def parse(page):
    page.headlines(
        r"unionpayintl\.com/cardholderServ/serviceCenter/wap/merchant/\d+",
        r"优惠|立减|折|满|减免|返现|免费|赠送|减价|返还|OFF",
    )
