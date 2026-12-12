from ..page import CIVIC

HOST = "www.sz.gov.cn"


def parse(page):
    page.headlines(
        r"sz\.gov\.cn/cn/xxgk/zfxxgj/zwdt/content/post_\d+\.html",
        CIVIC + r"|购机补贴|乐购深圳|餐饮券|住宿券|购车奖励",
    )
