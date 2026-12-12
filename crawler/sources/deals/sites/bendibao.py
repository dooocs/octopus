from ..page import CIVIC

HOST = "hz.bendibao.com"


def parse(page):
    page.headlines(
        r"\w+\.bendibao\.com/(?:news|tour|xiuxian)/\d+/\d+\.s?html?",
        CIVIC + r"|领券|购车券|惠民消费|文旅券|购车补贴|补贴申领|免费活动",
    )
