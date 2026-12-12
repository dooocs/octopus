"""Discount discovery. Site modules are loaded only in their own worker."""

# Stable sub_source_type suffix in Octopus -> ID in the user's source catalog.
# URLs, enabled flags and the 优惠信息 tag stay in the existing managed configs.
CATALOG = {
    "meituan": "S01",
    "jd_guides": "S02",
    "manmanbuy": "S03",
    "yangmaodui": "S04",
    "jiquan": "S05",
    "isunfox": "S06",
    "55haitao": "S07",
    "hxm5": "S08",
    "linuxdo": "S09",
    "zuankeba": "S10",
    "mfzy": "S11",
    "wool_payments": "S12",
    "psbc": "S13",
    "abchina": "S14",
    "cib": "S15",
    "ccb_beijing": "S16",
    "czbank": "S17",
    "unionpayintl": "S18",
    "bendibao": "S19",
    "mct": "S20",
    "nanjing": "S21",
    "beijing": "S22",
    "shenzhen": "S23",
    "zjol": "S24",
    "hzzx": "S25",
    "xinhua_js": "S26",
    "hilton": "S27",
    "ihg": "S28",
    "mergeek": "S29",
    "ios_cn": "S30",
    "appinn": "S31",
    "ithome": "S32",
    "gamerpower": "S33",
    "indiegala": "S34",
    "aliyun": "S35",
    "tencent_cloud": "S36",
    "huawei_cloud": "S37",
    "github_education": "S38",
    "azure_student": "S39",
    "apple_edu": "S40",
    "v2ex": "S41",
    "smzdm": "S42",
    "epic_free": "S43",
    "shanghai": "S44",
    "hangzhou": "S45",
    "unionpay_cn": "S46",
}
TAG = "优惠信息"


def site_name(sub: str) -> str:
    name = sub.removeprefix("deals_")
    if not sub.startswith("deals_") or name not in CATALOG:
        raise DealError("unknown_site", "validate_config", "核对 sub_source_type 与解析器目录")
    return name


def module_name(site: str) -> str:
    return "haitao55" if site == "55haitao" else site


class DealError(RuntimeError):
    """Only controlled diagnostic fields cross the worker boundary."""

    def __init__(self, code: str, stage: str, hint: str, **fields):
        self.detail = dict(code=code, stage=stage, hint=hint, **fields)
        super().__init__(f"{code} [{stage}] {hint}")


def failure(exc, stage):
    if isinstance(exc, DealError):
        return dict(exc.detail)
    info = dict(
        code=f"{stage}_error",
        stage=stage,
        exception=type(exc).__name__,
        hint="检查该来源的输入字段、运行阶段和数据库写入权限",
    )
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None:
        info["http_status"] = status
    return info
