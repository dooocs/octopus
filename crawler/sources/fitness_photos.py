"""Read original photo posts from the enrolled Sina and Instagram profiles."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from email.utils import parsedate_to_datetime
from time import sleep
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import json
import re

from lxml import html
import requests

from crawler.core.contracts import ChannelSpec, RawItem, SourceAdapterBase, SourceRecord
from crawler.core.registry import register_adapter
from crawler.sources.spec_helpers import STRING, STRING_ARRAY, default_input, input_schema

ASSETS = Path(__file__).with_name("fitness_assets")
CREATORS = {p["key"]: p for p in json.loads((ASSETS / "creators.json").read_text())}
SHANGHAI = ZoneInfo("Asia/Shanghai")
ACTIVITY = re.compile(r"健身|运动|球场|球馆|打球|打卡跑|跑步|晨跑|夜跑|训练日|铁馆|撸铁|举铁|练腿|练背|练肩|力量训练|徒步|爬山|网球|羽毛球|匹克球|橄榄球|骑行|瑜伽|普拉提|游泳|gym|workout|training|tennis|pilates|hiking|morning run|running|lifting|fitness", re.I)
EXCLUDE = re.compile(r"教程|讲解|怎么练|动作分解|跟练|纠正|教学|优惠|抽奖|购买|领券|下单|链接在|转发微博|sponsored|discount|promo code|how to|tutorial|link in bio|paid partnership|#ad\b", re.I)
PROFILE_HEADERS = {"User-Agent": "AmazingIndex/1.0 (+https://www.amazingindex.com/about)", "Accept": "text/html"}
IG_DATE = r"([A-Za-z]+ \d{1,2}, \d{4})"


def published(value):
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)


def retry_delay(header):
    if not header:
        return 3
    if header.isdigit():
        return int(header)
    try:
        release = parsedate_to_datetime(header)
        return max(1, (release - datetime.now(release.tzinfo)).total_seconds() + 1)
    except (TypeError, ValueError, OverflowError):
        return None


def page(url):
    for attempt in range(2):
        with requests.get(url, headers=PROFILE_HEADERS, timeout=(6, 18), stream=True) as response:
            if response.status_code not in (429, 500, 502, 503, 504) or attempt:
                response.raise_for_status()
                if "text/html" not in response.headers.get("Content-Type", ""):
                    raise ValueError("unexpected author page response")
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    data.extend(chunk)
                    if len(data) > 6_000_000:
                        raise ValueError("public page exceeds size limit")
                return html.fromstring(bytes(data), parser=html.HTMLParser(encoding="utf-8"))
            # A longer server-requested delay is deferred to a later scheduled collection.
            delay = retry_delay(response.headers.get("Retry-After"))
            if delay is None or delay > 25 or (response.status_code == 429 and not response.headers.get("Retry-After")):
                response.raise_for_status()
        sleep(delay)


def listing(person):
    doc = page(person["profile"])
    if person["platform"] == "sina":
        links = doc.xpath('//a[@class="post-link"]')
        if not any(a.xpath('.//*[@class="uname"]/text()') == [person["account"]] for a in links):
            raise ValueError("public timeline did not identify the enrolled author")
        for link in links:
            if link.xpath('.//*[@class="uname"]/text()') != [person["account"]] or link.xpath('.//*[@class="post-repost"]'):
                continue
            match = re.fullmatch(r"/news/detail/(\d+)\.html", link.get("href", ""))
            stamp = "".join(link.xpath('.//*[@class="time"]/text()')).strip()
            if match and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", stamp):
                yield match[1], stamp, "".join(link.xpath('.//*[@class="post-text"]//text()'))
        return
    account = person["account"]
    if f"(@{account})" not in "".join(doc.xpath('//meta[@property="og:title"]/@content')).lower():
        raise ValueError("public Instagram profile unavailable")
    for link in doc.xpath('//a[.//img]'):
        match = re.fullmatch(rf"/{re.escape(account)}/p/([\w-]+)/", link.get("href", ""))
        alt = "".join(link.xpath('.//img/@alt'))
        date_match = re.search(r"\bon " + IG_DATE, alt, re.I)
        if match:
            day = datetime.strptime(date_match[1], "%B %d, %Y").date().isoformat() if date_match else None
            yield match[1], day, alt


def source_photo(person, post_id):
    account = person["account"]
    if person["platform"] == "sina":
        url = f"https://www.sina.cn/news/detail/{post_id}.html"
        doc = page(url)
        author = "".join(doc.xpath('//*[@class="user-info"]//*[@class="username"]//text()')).strip()
        if author != account:
            return None
        region = '//article[@class="article-content"]'
        caption = " ".join(doc.xpath(region + '/p//text()'))
        photos = doc.xpath(region + '/*[@class="image-grid"]/img/@src')
        stamp = "".join(doc.xpath('//*[@class="user-info"]//*[@class="pub-time"]/text()')).strip()
        if not photos or not (urlsplit(photos[0]).hostname or "").endswith(".sinaimg.cn"):
            return None
        day = datetime.strptime(stamp, "%y-%m-%d %H:%M").replace(tzinfo=SHANGHAI).isoformat(timespec="minutes")
    else:
        url = f"https://www.instagram.com/{account}/p/{post_id}/"
        direct = f"https://www.instagram.com/p/{post_id}/"
        doc = page(direct)
        meta = {e.get("property"): e.get("content", "") for e in doc.xpath('//meta[@property]')}
        description = meta.get("og:description", "")
        m = re.search(r" - " + re.escape(account) + r" on " + IG_DATE + r":\s*(.*)", description, re.I | re.S)
        if meta.get("og:url", "").rstrip("/") != url.rstrip("/") or not m:
            return None
        caption = m[2].strip().strip('"')
        day = datetime.strptime(m[1], "%B %d, %Y").date().isoformat()
        if not suitable(caption):
            return None
        embed = page(direct + "embed/")
        anchor = embed.xpath('//a[contains(concat(" ", @class, " "), " EmbeddedMedia ")]')
        if not anchor or urlsplit(anchor[0].get("href", "")).path.strip("/") not in {f"p/{post_id}", f"{account}/p/{post_id}"}:
            return None
        photos = anchor[0].xpath('./img[@class="EmbeddedMediaImage"]/@src')
        if not photos or not (urlsplit(photos[0]).hostname or "").endswith((".cdninstagram.com", ".fbcdn.net")):
            return None
    if not suitable(caption) or urlsplit(photos[0]).scheme != "https":
        return None
    return {**person, "source": url, "published": day, "photo_url": photos[0],
            "caption": " ".join(caption.split())[:280], "alt": f'{person["name"]}分享的运动日常照片'}


def suitable(text):
    return bool(ACTIVITY.search(text)) and not EXCLUDE.search(text)


def photo_record(person):
    return SourceRecord(identity=person["source"], url=person["source"], title=person["name"] + "的运动日常",
                        content=person["caption"], author_id=person["key"], author_url=person["profile"],
                        source_published_date=published(person["published"]),
                        context_content={k: person[k] for k in ("key", "platform", "tag", "account", "alt", "published")},
                        extra={"photo_url": person.get("photo_url", "")})


def collect_creator(person, since, until):
    result = []
    entries = list(dict.fromkeys(listing(person)))
    for post_id, date, teaser in entries[:12]:
        if date and not since < published(date) <= until:
            continue
        if person["platform"] == "sina" and not suitable(teaser):
            continue
        post = source_photo(person, post_id)
        if post and since < published(post["published"]) <= until:
            result.append(photo_record(post))
    print(f'{person["name"]}: {len(entries)} original posts listed, {len(result)} eligible photos', flush=True)
    return result


@register_adapter
class FitnessPhotos(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="fitness_photos", label="运动日常照片", group="Social", default_source_type="social", default_item_type="post",
        input_schema_version=1, input_schema=input_schema(source={"creators": STRING_ARRAY}, fetch={"since": STRING}),
        default_input=default_input(source={"creators": list(CREATORS)}, fetch={"since": ""}),
        description="订阅指定运动创作者的原创图文，保留原帖时间。",
    )

    def discover(self, ctx, config):
        until = datetime.now(SHANGHAI)
        start = config.input.fetch.get("since")
        since = max(published(start), until - timedelta(days=7)) if start else until - timedelta(days=2)
        people = [CREATORS[key] for key in config.input.source["creators"]]
        records = []
        failures = []
        with ThreadPoolExecutor(max_workers=3) as sina, ThreadPoolExecutor(max_workers=1) as instagram:
            futures = []
            for person in people:
                pool = instagram if person["platform"] == "instagram" else sina
                futures.append((person, pool.submit(collect_creator, person, since, until)))
            for person, future in futures:
                try:
                    records.extend(future.result())
                except Exception as exc:
                    failures.append(person["key"])
                    status = f"HTTP {exc.response.status_code}" if isinstance(exc, requests.HTTPError) and exc.response is not None else type(exc).__name__
                    print(f'::warning::{person["name"]}: could not read public posts ({status})', flush=True)
        ctx.state["unavailable"] = failures
        return records

    def normalize(self, ctx, record, config):
        return RawItem(title=record.title, original_url=record.url, source_type=config.source_type,
                       item_type=config.item_type, author=record.author_id, author_url=record.author_url,
                       body_text=record.content, published_at=record.source_published_date,
                       context_content=record.context_content, extra=record.extra)
