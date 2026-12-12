HOST = "www.ithome.com"


def parse(page):
    page.headlines(
        r"ithome\.com/\d+/\d+/\d+\.htm",
        r"限免|免费领|直降|国补|立减|领券|喜加一|到手价|低至|白菜价|免费入库|折扣|券后|新低|满\d+减",
        date_selector="time, .list-date",
    )
