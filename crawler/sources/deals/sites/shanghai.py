from ..page import CIVIC

HOST = "www.shanghai.gov.cn"


def parse(page):
    page.headlines(
        r"shanghai\.gov\.cn/nw17239/\d{8}/[\w-]+\.html",
        CIVIC + r"|乐品上海|沪动|餐饮券|观影券|体育券|商圈优惠",
    )
