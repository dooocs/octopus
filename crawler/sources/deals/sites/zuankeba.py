from ..page import DEAL

HOST = "www.zuankeba.cn"


def parse(page):
    page.headlines(r"zuankeba\.cn/d/[\w/-]+\.html", DEAL.pattern + r"|领券|话费|必中|抽奖|秒到|积分兑")
