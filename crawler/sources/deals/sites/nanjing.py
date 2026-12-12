from ..page import CIVIC

HOST = "www.nanjing.gov.cn"


def parse(page):
    page.headlines(
        r"nanjing\.gov\.cn/bmdt/\d{6}/t\d+_\d+\.html",
        CIVIC + r"|一票多享|演唱会福利|住宿券|文旅礼包",
    )
