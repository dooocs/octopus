from ..page import CIVIC

HOST = "www.hzzx.gov.cn"


def parse(page):
    page.headlines(
        r"hzzx\.gov\.cn/cshz/content/\d{4}-\d+/\d+/content_\d+\.htm",
        CIVIC + r"|电影补贴|观影券|文旅卡|文化惠民",
        selector="dt a[href]",
        date_selector="dd",
    )
