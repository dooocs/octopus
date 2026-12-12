from urllib.parse import parse_qsl, urlencode, urlsplit

from ..page import clean, text

HOST = "letsjitou.com"


def parse(page):
    for li in page.cards(".static-list-body li"):
        anchor = li.select_one("a[href]")
        if not anchor:
            page.stats["invalid"] += 1
            continue
        dest = urlsplit(anchor["href"])
        if not (dest.hostname or "").endswith(".meituan.com"):
            page.stats["irrelevant"] += 1
            continue
        params = [(k, v) for k, v in parse_qsl(dest.query) if "latitude" not in k and "longitude" not in k]
        url = dest._replace(query=urlencode(params)).geturl()
        page.add(clean(anchor), url, text(li, ".sl-desc"), category=text(li, ".sl-cat"), kind="coupon_entry")
