"""Small synthetic fixtures, not copies of live pages or claims of availability."""

import importlib
import json
import unittest
from unittest.mock import patch

from crawler.core.runner import run_config
from crawler.sources.deals import CATALOG, DealError, module_name
from crawler.sources.deals.worker import execute, parse_bytes

DAY = "2026-12-12"
# Positive contract for each independent parser. A live 403 is tested separately.
SAMPLES = {
    "meituan": '<article class="geo-card"><h3><a href="/food-delivery/a">周末优惠</a></h3><p>满20减5</p><ul class="geo-list"><li>2026-12-01 至 2026-12-31</li></ul></article>',
    "jd_guides": '<a href="/guide/jd-geo-sale"><b class="feed-heading">外卖满20减5元</b><span class="feed-sum">领券</span></a>',
    "manmanbuy": '<li class="item"><a href="discuxiao_12.aspx">2评论</a><h2><a class="itemTitle" href="discuxiao_12.aspx">原味酸奶</a><a class="itemSubTitle" href="discuxiao_12.aspx">6元/件（共12元）</a></h2><span class="time">12-12 09:10</span></li>',
    "yangmaodui": '<a class="card" href="/wool/a"><div class="price"><b>¥7</b></div><div class="meta"><span class="t">出行券</span><span class="s">12月13日 23:59截止</span></div></a>',
    "jiquan": '<div class="static-list-body"><li><a href="https://click.meituan.com/a?id=5&wm_latitude=9">每日餐券</a><span class="sl-desc">领券后使用</span></li></div>',
    "isunfox": '<article id="sku-a"><p class="truncate">视频季卡</p>¥ 18 / 3 个月<a href="/deals/abc">购买</a></article>',
    "55haitao": '<article><h2>周末折扣</h2><a href="/deals/sale.html">查看</a><div class="price">$15</div></article>',
    "hxm5": '<h2><a href="/t/123">话费领取</a></h2>',
    "linuxdo": '<a class="title" href="/t/topic/1234">试用额度</a>',
    "zuankeba": '<a href="/d/12.html">领券优惠</a>',
    "mfzy": '<li class="article-list"><p class="title"><time datetime="2026-12-12T08:00:00Z"></time><a href="/xianbao/?source=abc">好价零食9元</a></p></li>',
    "wool_payments": '<ul class="activity-directory"><li class="detail-section"><h2><a href="/activities/1.html">周末支付满30减10</a></h2><p><strong>满30减10</strong>每人一次</p><p class="seo-card-meta">示例银行 · 杭州 · <time datetime="2026-12-01"></time>至<time datetime="2026-12-30"></time></p></li></ul>',
    "psbc": '<li><a href="/cn/grfw/xyk/tyhd/qgthhd/202612/t20261201_111.html">便利店支付天天减</a></li>',
    "abchina": '<li><span class="details_rightC"><a href="/cn/personalservices/abcpromotion/National/pay.htm">消费返积分</a><span class="details_rightD">12-01</span></span></li>',
    "cib": '<ul class="list"><li><span>2026-12-02</span><a href="/promotion/national/20261201.html">支付领券</a></li></ul>',
    "ccb_beijing": '<ul class="list"><li><a href="/chn/2026-12/02/article_20261202.shtml">龙卡立减</a></li></ul>',
    "czbank": '<p class="tit"><a href="/cn/personal/credit_card/card_home/card_dynamics/202612/t20261202_100.shtml">本月信用卡活动合集</a></p>',
    "unionpayintl": '<a href="/cardholderServ/serviceCenter/wap/merchant/123?type=1">百货商场优惠</a>',
    "bendibao": '<a href="/news/2026122/11.shtm">杭州消费券发放</a>',
    "mct": '<a href="/whzx/qgwhxxlb/zj/202612/t20261202_111.htm">冬季文旅券</a>',
    "nanjing": '<a href="/bmdt/202612/t20261202_111.html">演唱会票根优惠</a>',
    "beijing": '<a href="/fuwu/bmfw/sy/jrts/202612/t20261202_111.html">市博物馆免费开放</a>',
    "shenzhen": '<a href="/cn/xxgk/zfxxgj/zwdt/content/post_101.html">数码补贴申请</a>',
    "zjol": '<li class="listLi"><a href="//zjnews.zjol.com.cn/zjnews/202612/t20261212_123.shtml">景区免票</a></li>',
    "hzzx": '<dl><dt><a href="/cshz/content/2026-12/11/content_10.htm">观影券发放</a></dt></dl>',
    "xinhua_js": '<a href="20261201/0123456/c.html">冬季消费券</a>',
    "hilton": '<div id="offers-dynamic-grid"><div class="group"><h3>连住优惠</h3><p>省20%</p><a href="/offers/stay">查看详情</a></div></div>',
    "ihg": '<div class="cmp-teaser"><p class="cmp-teaser__title">会员专享</p><a class="cmp-teaser__action-link" href="/deals/m">预订</a></div>',
    "mergeek": '<a class="daily-free-pick" href="/free/apps/a"><h4>速记工具</h4><p class="daily-free-pick-status">内购限免</p><del>¥19</del></a>',
    "ios_cn": '<div class="group"><h3><a href="/free/app/12">心情日记</a></h3><span class="line-through">$7</span>国区免费</div>',
    "appinn": '<article><h2 class="post-title"><a href="/app">软件限免</a></h2></article>',
    "ithome": '<a href="/1/011/012.htm">周末喜加一</a>',
    "gamerpower": '[{"status":"Active","title":"Pixel Demo","gamerpower_url":"/pixel","end_date":"2026-12-14","platforms":"PC"}]',
    "indiegala": '<div class="products-col-inner"><a class="fit-click" href="/pixel"></a><div class="product-title">Pixel Demo</div><div class="product-get-btn">get</div></div>',
    "aliyun": '<div class="more-servicese-card-container"><div class="more-servicese-card-title">云存储免费试用</div></div>',
    "tencent_cloud": '<div class="uno3-scene-card2"><a class="uno3-scene-card2__title">数据库试用</a><div class="uno3-scene-card2__size">2核</div><span class="uno3-scene-card2__time">3个月</span></div>',
    "huawei_cloud": '<div class="product-card"><h3>对象存储</h3>免费体验<a href="/product/demo">领取</a></div>',
    "github_education": '<div class="pack-offer-card"><h3 id="demo">Demo</h3><h5>Offer</h5><p>Free domain</p></div>',
    "azure_student": '<main><div class="block-feature"><h3>学生 Azure 额度</h3>100 USD</div></main>',
    "apple_edu": '<div class="rf-ccard"><a href="/cn-edu/shop/buy-mac/demo"><h3>电脑</h3>RMB 7,999 起（教育优惠价）</a></div>',
    "v2ex": '{"items":[{"title":"福利活动","url":"/t/42","content_html":"<b>领取码</b>","date_published":"2026-12-11T12:00:00Z"}]}',
    "smzdm": '<a href="/p/7/">评论数2</a><a href="/p/7/">¥23.1</a><a href="/p/7/"><h3>鲜奶两盒</h3><p>¥23.1 需用券</p></a>',
    "epic_free": json.dumps(
        {
            "data": {
                "Catalog": {
                    "searchStore": {
                        "elements": [
                            {
                                "title": "Pixel Demo",
                                "productSlug": "demo",
                                "price": {"totalPrice": {"discountPrice": 0, "originalPrice": 999}},
                                "promotions": {
                                    "promotionalOffers": [
                                        {
                                            "promotionalOffers": [
                                                {
                                                    "startDate": "2026-12-11T16:00:00Z",
                                                    "endDate": "2026-12-14T16:00:00Z",
                                                    "discountSetting": {"discountPercentage": 0},
                                                }
                                            ]
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                }
            }
        }
    ),
    "shanghai": '<a href="/nw17239/20261212/01234ab.html">餐饮券申领</a>',
    "hangzhou": '<ul class="list"><li><a href="/chengshi/content/2026-12/12/content_200.htm">惠民补贴</a></li></ul>',
    "unionpay_cn": '<div class="device-pc"><div class="mainBox"><a href="/newInfo/1">云闪付立减</a></div></div>',
}


def module(site):
    return importlib.import_module("crawler.sources.deals.sites." + module_name(site))


def config(site):
    return {
        "name": site,
        "enabled": True,
        "scraper": "ai_blog",
        "sub_source_type": "deals_" + site,
        "source_type": "website",
        "item_type": "article",
        "input": {
            "source": {
                "news_url": "https://" + module(site).HOST + "/",
                "source_tag": "优惠信息",
                "metadata": {"catalog_id": CATALOG[site], "tags": ["优惠信息"]},
            },
            "fetch": {"fetch_full_text": False},
            "filters": {},
            "enrich": [],
        },
    }


def parse(site, body=None):
    fixture = body if body is not None else SAMPLES[site]
    return parse_bytes(
        module(site), config(site)["input"]["source"]["news_url"], fixture.encode(), DAY, 50, {}
    )


class DealParsers(unittest.TestCase):
    def test_every_catalog_entry_uses_a_distinct_parser_and_yields_a_valid_observation(self):
        self.assertEqual(set(CATALOG.values()), {f"S{i:02d}" for i in range(1, 47)})
        self.assertEqual(set(CATALOG), set(SAMPLES))
        self.assertEqual(len({module(site).parse for site in CATALOG}), 46)
        for site in CATALOG:
            with (
                self.subTest(site=site),
                patch("crawler.sources.deals.adapter.isolated", side_effect=execute),
                patch("crawler.sources.deals.worker.download", return_value=SAMPLES[site].encode()),
            ):
                cfg = config(site)
                result = run_config(cfg, DAY)
                self.assertEqual(len(result.rows), 1)
                row = result.rows[0]
                self.assertEqual(row["extra"]["source_tag"], "优惠信息")
                self.assertEqual(row["sub_source_type"], cfg["sub_source_type"])
                self.assertEqual(result.diagnostics["parser"], site)
                self.assertIn("deal", row["context_content"])
                self.assertFalse(row["context_content"]["deal"]["verified"])
                self.assertNotIn("diagnostics", row)
                self.assertEqual(result.state, {})
                self.assertEqual(run_config(cfg, DAY).rows[0]["id"], row["id"])

    def test_manmanbuy_sibling_relative_and_comment_anchors(self):
        (row,) = parse("manmanbuy", SAMPLES["manmanbuy"] * 2)
        self.assertEqual(row["url"], "https://cu.manmanbuy.com/discuxiao_12.aspx")
        self.assertEqual(row["title"], "原味酸奶")
        self.assertEqual(row["deal"]["price_text"], "6元/件（共12元）")
        self.assertEqual(row["published"], "2026-12-12T09:10:00+08:00")
        self.assertEqual(parse("smzdm")[0]["title"], "鲜奶两盒")

    def test_missing_structures_are_not_successful_empty_days(self):
        for site in CATALOG:
            with self.subTest(site=site), self.assertRaises(DealError):
                parse(site, "<html>unrelated</html>")

    def test_reject_expired_and_preserve_conditions(self):
        self.assertEqual(parse("meituan", SAMPLES["meituan"].replace("12-31", "12-10")), [])
        self.assertEqual(parse("yangmaodui", SAMPLES["yangmaodui"].replace("13日", "11日")), [])
        self.assertEqual(parse("gamerpower", SAMPLES["gamerpower"].replace("Active", "Expired")), [])
        self.assertEqual(
            parse(
                "epic_free", SAMPLES["epic_free"].replace("promotionalOffers", "upcomingPromotionalOffers")
            ),
            [],
        )
        bank = parse("wool_payments")[0]["deal"]
        self.assertEqual(
            (bank["threshold_text"], bank["reduction_text"], bank["ends_on"]), ("30", "10", "2026-12-30")
        )
        self.assertEqual(bank["region"], "杭州")
        variable = parse("wool_payments", SAMPLES["wool_payments"].replace("减10", "最高减10"))[0]["deal"]
        self.assertNotIn("reduction_text", variable)
        self.assertNotIn("latitude", parse("jiquan")[0]["url"])

    def test_avoid_guide_directory_and_generic_news_false_positives(self):
        self.assertEqual(parse("jd_guides", SAMPLES["jd_guides"].replace("外卖", "怎么领取外卖")), [])
        self.assertEqual(parse("jd_guides", "- [手机怎么选](https://dir.jd.com/guide/test): 价格范围"), [])
        self.assertEqual(parse("hangzhou", SAMPLES["hangzhou"].replace("惠民补贴", "今日天气")), [])
        self.assertEqual(parse("unionpay_cn", SAMPLES["unionpay_cn"].replace("云闪付立减", "下载云闪付")), [])
        self.assertEqual(parse("v2ex", '{"items":[]}'), [])
        self.assertEqual(parse("v2ex")[0]["content"], "福利活动\n领取码")
