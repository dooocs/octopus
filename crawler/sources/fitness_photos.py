"""Read and attribute original photo posts from the enrolled public profiles."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from email.utils import parsedate_to_datetime
from time import sleep
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import json
import re

from lxml import etree, html
import requests

from crawler.core.contracts import ChannelSpec, RawItem, SourceAdapterBase, SourceRecord
from crawler.core.registry import register_adapter
from crawler.sources.instagram_local import select_instagram_windows
from crawler.sources.spec_helpers import STRING, STRING_ARRAY, default_input, input_schema

ASSETS = Path(__file__).with_name("fitness_assets")


def load_creators(filename):
    profiles = json.loads((ASSETS / filename).read_text(encoding="utf-8"))
    return {person["key"]: person for person in profiles}


SUBSCRIPTIONS = load_creators("subscriptions.json")
CREATORS = {**load_creators("creators.json"), **SUBSCRIPTIONS}
SHANGHAI = ZoneInfo("Asia/Shanghai")
EXCLUDE = re.compile(r"教程|讲解|怎么练|动作分解|跟练|纠正|教学|优惠|抽奖|购买|领券|下单|链接在|转发微博|sponsored|discount|promo code|how to|tutorial|link in bio|paid partnership|#ad\b", re.I)
PROFILE_HEADERS = {"User-Agent": "AmazingIndex/1.0 (+https://www.amazingindex.com/about)", "Accept": "text/html"}
IG_DATE = r"([A-Za-z]+ \d{1,2}, \d{4})"
BLOG_FEEDS = {
    "ameba": "https://rssblog.ameba.jp/{account}/rss20.xml",
    "naver": "https://rss.blog.naver.com/{account}.xml",
}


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


class InstagramPageError(ValueError):
    """A static diagnostic, never text from the upstream page."""


def failure_summary(exc):
    if isinstance(exc, InstagramPageError):
        return str(exc)
    if not isinstance(exc, requests.HTTPError) or exc.response is None:
        return type(exc).__name__
    response = exc.response
    status = f"HTTP {response.status_code}"
    # Identify the original request even when the response followed a redirect.
    # Do not log URLs, request headers, or response bodies.
    original = response.history[0] if response.history else response
    url = urlsplit(original.url or "")
    if url.hostname != "www.instagram.com":
        return status
    stage = "post" if url.path.startswith("/p/") else "profile"
    status += f", Instagram {stage}, redirects={len(response.history)}"
    if response.status_code == 429:
        header = response.headers.get("Retry-After")
        seconds = retry_delay(header) if header else None
        wait = f"{seconds}s" if seconds is not None else ("invalid" if header else "absent")
        status += f", Retry-After={wait}"
    return status


def page(url, *, rss=False):
    headers = {**PROFILE_HEADERS, "Accept": "application/rss+xml, application/xml, text/xml"} if rss else PROFILE_HEADERS
    for attempt in range(2):
        try:
            response = requests.get(url, headers=headers, timeout=(6, 18), stream=True)
        except requests.Timeout:
            if attempt:
                raise
            sleep(3)
            continue
        with response:
            if response.status_code not in (429, 500, 502, 503, 504) or attempt:
                response.raise_for_status()
                mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                expected = ("application/rss+xml", "application/xml", "text/xml") if rss else ("text/html",)
                if mime not in expected:
                    raise ValueError("unexpected author page response")
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    data.extend(chunk)
                    if len(data) > 6_000_000:
                        raise ValueError("public page exceeds size limit")
                if rss:
                    return etree.fromstring(bytes(data), parser=etree.XMLParser(resolve_entities=False, no_network=True))
                return html.fromstring(bytes(data), parser=html.HTMLParser(encoding="utf-8"), base_url=response.url)
            # A longer server-requested delay is deferred to a later scheduled collection.
            delay = retry_delay(response.headers.get("Retry-After"))
            if delay is None or delay > 25 or (response.status_code == 429 and not response.headers.get("Retry-After")):
                response.raise_for_status()
        sleep(delay)


def json_objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from json_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from json_objects(child)


def public_media_objects(doc, needle):
    for script in doc.xpath('//script[@type="application/json"]/text()'):
        if needle not in script:
            continue
        try:
            data = json.loads(script)
        except ValueError:
            continue
        for item in json_objects(data):
            if item.get("code") and item.get("media_type") and isinstance(item.get("user"), dict):
                yield item


def instagram_summary(doc, account):
    matched = f"(@{account})" in "".join(doc.xpath('//meta[@property="og:title"]/@content')).lower()
    links = len(doc.xpath('//a[contains(@href,"/p/")]'))
    scripts = len(doc.xpath('//script[@type="application/json"]'))
    return f"owner={matched}, links={links}, JSON scripts={scripts}"


def listing(person, *, doc=None):
    if doc is None:
        doc = page(person["profile"])
    account = person["account"]
    if person["platform"] == "sina":
        links = doc.xpath('//a[@class="post-link"]')
        if not any(a.xpath('.//*[@class="uname"]/text()') == [account] for a in links):
            raise ValueError("author timeline unavailable")
        for link in links:
            if link.xpath('.//*[@class="uname"]/text()') != [account] or link.xpath('.//*[@class="post-repost"]'):
                continue
            match = re.fullmatch(r"/news/detail/(\d+)\.html", link.get("href", ""))
            stamp = "".join(link.xpath('.//*[@class="time"]/text()')).strip()
            if match and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", stamp):
                yield match[1], stamp
        return
    owned = {}
    for media in public_media_objects(doc, account):
        if media["user"].get("username") == account and media["media_type"] in (1, 8) and media.get("taken_at"):
            owned[media["code"]] = datetime.fromtimestamp(media["taken_at"], timezone.utc).isoformat()
    if f"(@{account})" in "".join(doc.xpath('//meta[@property="og:title"]/@content')).lower():
        for link in doc.xpath('//a[.//img]'):
            match = re.fullmatch(rf"/{re.escape(account)}/p/([\w-]+)/", link.get("href", ""))
            if match:
                alt = "".join(link.xpath('.//img/@alt'))
                date_match = re.search(r"\bon " + IG_DATE, alt, re.I)
                day = datetime.strptime(date_match[1], "%B %d, %Y").date().isoformat() if date_match else None
                owned.setdefault(match[1], day)
    if not owned:
        path = urlsplit(doc.base_url or "").path
        if path.startswith("/accounts/login") or doc.xpath('//form[contains(@action,"/accounts/login")]'):
            raise InstagramPageError("Instagram profile: login page")
        if path.startswith(("/challenge/", "/checkpoint/")):
            raise InstagramPageError("Instagram profile: verification required")
        raise InstagramPageError("Instagram profile: no identifiable photo posts, " + instagram_summary(doc, account))
    yield from owned.items()


def visible_text(node):
    # Preserve intentional line breaks, inline mentions, hashtags and emoji alt text.
    if node.tag == "br":
        return "\n"
    if node.tag == "img":
        return node.get("alt", "")
    return (node.text or "") + "".join(visible_text(child) + (child.tail or "") for child in node if isinstance(child.tag, str))


def trusted_image(url, platform):
    parts = urlsplit(url)
    suffixes = (".sinaimg.cn",) if platform == "sina" else (".cdninstagram.com", ".fbcdn.net")
    return parts.scheme == "https" and bool(parts.hostname and parts.hostname.endswith(suffixes))


def parse_sina(person, post_id, doc):
    owner = "".join(doc.xpath('//*[@class="user-info"]//*[@class="username"]//text()')).strip()
    if not owner:
        raise ValueError("public Sina post unavailable")
    if owner != person["account"]:
        return None
    articles = doc.xpath('//article[@class="article-content"]')
    if not articles:
        raise ValueError("public Sina post text unavailable")
    article = articles[0]
    # Related stories and comments are siblings of the primary paragraphs/grid.
    images = article.xpath('./*[@class="image-grid"]/img')
    photos = [{"url": re.sub(r"^http:", "https:", i.get("src", "")), "alt": i.get("alt", "")} for i in images]
    if not photos or any(not trusted_image(i["url"], "sina") for i in photos):
        return None
    caption = "\n\n".join(visible_text(p).strip() for p in article.xpath('./p'))
    stamp = "".join(doc.xpath('//*[@class="user-info"]//*[@class="pub-time"]/text()')).strip()
    day = datetime.strptime(stamp, "%y-%m-%d %H:%M").replace(tzinfo=SHANGHAI).isoformat(timespec="minutes")
    return {"source": f"https://www.sina.cn/news/detail/{post_id}.html", "published": day, "caption": caption,
            "photos": photos}


def parse_instagram(person, post_id, doc):
    account = person["account"]
    url = f"https://www.instagram.com/{account}/p/{post_id}/"
    canonical = doc.xpath('//meta[@property="og:url"]/@content')
    if not canonical:
        raise InstagramPageError("Instagram post: missing canonical URL")
    if canonical[0].rstrip("/") != url.rstrip("/"):
        return None
    media = next((m for m in public_media_objects(doc, post_id)
                  if m["code"] == post_id and m["user"].get("username") == account), None)
    if not media or not media.get("taken_at") or "caption" not in media:
        raise InstagramPageError("Instagram post: missing owner media, timestamp or caption")
    caption = media["caption"]
    if caption is not None and (not isinstance(caption, dict) or not isinstance(caption.get("text"), str)):
        return None
    if media["media_type"] == 8:
        gallery = [item for item in (media.get("carousel_media") or []) if item.get("media_type") == 1]
    elif media["media_type"] == 1:
        gallery = [media]
    else:
        return None
    if not gallery:
        return None
    photos = []
    for item in gallery:
        candidates = (item.get("image_versions2") or {}).get("candidates") or []
        if not candidates or not trusted_image(candidates[0].get("url", ""), "instagram"):
            return None
        photos.append({"url": candidates[0]["url"], "alt": item.get("accessibility_caption") or ""})
    stamp = datetime.fromtimestamp(media["taken_at"], SHANGHAI).isoformat(timespec="seconds")
    return {"source": url, "published": stamp, "caption": caption["text"] if caption else "", "photos": photos}


def source_photo(person, post_id):
    if person["platform"] == "sina":
        return parse_sina(person, post_id, page(f"https://www.sina.cn/news/detail/{post_id}.html"))
    return parse_instagram(person, post_id, page(f"https://www.instagram.com/p/{post_id}/"))


def collect_blog(person, since, until):
    platform, account = person["platform"], person["account"]
    profile = person["profile"].rstrip("/")
    channel = page(BLOG_FEEDS[platform].format(account=account), rss=True).find("channel")
    if channel is None or channel.findtext("link", "").split("?")[0].rstrip("/") != profile:
        raise ValueError("unexpected creator RSS channel")
    suffix = r"/entry-\d+\.html" if platform == "ameba" else r"/\d+"
    permalink = re.compile(re.escape(profile) + suffix)
    items = channel.findall("item")
    result = []
    for item in items:
        url = item.findtext("link", "").split("?")[0]
        title = item.findtext("title", "").strip()
        if not permalink.fullmatch(url) or not title or EXCLUDE.search(title) or re.match(r"^(?:PR|AD|広告|광고)[:：]", title, re.I):
            continue
        stamp = parsedate_to_datetime(item.findtext("pubDate", ""))
        if stamp.tzinfo is None:
            raise ValueError("creator RSS date has no timezone")
        if not since <= stamp <= until:
            continue
        if platform == "ameba":
            article = page(url)
            if article.xpath('string(//meta[@property="og:url"]/@content)') != url:
                raise ValueError("unexpected Ameba article permalink")
            cover = article.xpath('string(//meta[@property="og:image"]/@content)')
            parts = urlsplit(cover)
            if not (parts.scheme == "https" and parts.netloc == "stat.ameba.jp"
                    and re.match(rf"^/user_images/\d+/\d+/{re.escape(account)}/", parts.path)):
                continue
        else:
            summary = html.fragment_fromstring(item.findtext("description") or "<div></div>", create_parent=True)
            cover = next((src for src in summary.xpath(".//img/@src")
                          if src.startswith("https://blogthumb.pstatic.net/")), None)
            if not cover:
                continue
        result.append(photo_record(person, {
            "source": url, "published": stamp.astimezone(SHANGHAI).isoformat(timespec="seconds"),
            "caption": title, "body_format": "author_title", "photos": [{"url": cover}],
            "channel_language": channel.findtext("language", ""),
        }))
    print(f'{person["name"]}: {len(items)} RSS entries, {len(result)} new photo posts in window', flush=True)
    return result


def photo_record(person, post):
    return SourceRecord(identity=post["source"], url=post["source"], title=person["name"] + "的运动日常",
                        content=post["caption"], author_id=person["key"], author_url=person["profile"],
                        source_published_date=published(post["published"]),
                        context_content={**{k: person[k] for k in ("key", "platform", "tag", "account")},
                                         "published": post["published"], "body_format": post.get("body_format", "author_original"),
                                         **({"channel_language": post["channel_language"]} if post.get("channel_language") else {})},
                        extra={"photos": post["photos"]})


def collect_creator(person, since, until):
    if person["platform"] in BLOG_FEEDS:
        return collect_blog(person, since, until)
    result = []
    entries = dict(listing(person))
    for post_id, stamp in entries.items():
        if stamp:
            if len(stamp) == 10:
                # A profile's day alone cannot rule out publication later on the cursor day.
                if published(stamp).date() < since.astimezone(SHANGHAI).date() - timedelta(days=1):
                    continue
            elif not since <= published(stamp) <= until:
                continue
        post = source_photo(person, post_id)
        if post and since <= published(post["published"]) <= until and not EXCLUDE.search(post["caption"]):
            result.append(photo_record(person, post))
    print(f'{person["name"]}: {len(entries)} originals listed, {len(result)} new photo posts in window', flush=True)
    return result


@register_adapter
class FitnessPhotos(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="fitness_photos", label="运动日常照片", group="Social", default_source_type="social", default_item_type="post",
        input_schema_version=1, input_schema=input_schema(source={"creators": STRING_ARRAY}, fetch={
            "since": STRING, "enrolled_at": {"type": "object", "additionalProperties": STRING},
        }),
        default_input=default_input(source={"creators": list(CREATORS)}, fetch={"since": ""}),
        description="订阅指定运动创作者的原创图文，保留原帖时间。",
    )

    def discover(self, ctx, config):
        until = datetime.now(SHANGHAI)
        start = config.input.fetch.get("since")
        enrolled = published(start) if start else until - timedelta(days=1)
        joined = config.input.fetch.get("enrolled_at", {})
        cursors = ctx.state.get("checked_through", {})
        profiles = ctx.state.pop("feed_profiles", CREATORS)
        people = [profiles[key] for key in config.input.source["creators"]]
        errors = {}
        # Instagram uses one queue. Respect an upstream rate limit across the remaining accounts.
        throttled = False

        def read(person, since):
            nonlocal throttled
            if person["platform"] == "instagram" and throttled:
                raise InstagramPageError("Instagram deferred after platform HTTP 429")
            try:
                return collect_creator(person, since, until)
            except requests.HTTPError as exc:
                if person["platform"] == "instagram" and exc.response is not None and exc.response.status_code == 429:
                    throttled = True
                raise

        records = []
        failures = []
        since_by_key = {}
        for person in people:
            key = person["key"]
            since = enrolled
            if joined.get(key):
                since = max(since, published(joined[key]) - timedelta(hours=person.get("initial_lookback_hours", 0)))
            if cursors.get(key):
                since = max(since, published(cursors[key]))
            since_by_key[key] = since

        local_posts, local_until = select_instagram_windows(
            ctx.local_windows, config.id, profiles, since_by_key, until
        )
        for person in people:
            key = person["key"]
            if key not in local_until:
                continue
            matched = [
                photo_record(person, post)
                for post in local_posts.get(key, [])
                if not EXCLUDE.search(post["caption"])
            ]
            records.extend(matched)
            cursors[key] = local_until[key]
            print(f'{person["name"]}: local Instagram window, {len(matched)} new photo posts in window', flush=True)

        with ThreadPoolExecutor(max_workers=3) as web, ThreadPoolExecutor(max_workers=1) as instagram:
            futures = []
            for person in people:
                key = person["key"]
                if key in local_until:
                    continue
                pool = instagram if person["platform"] == "instagram" else web
                futures.append((person, pool.submit(read, person, since_by_key[key])))
            for person, future in futures:
                try:
                    records.extend(future.result())
                    cursors[person["key"]] = until.isoformat()
                except Exception as exc:
                    failures.append(person["key"])
                    errors[person["key"]] = failure_summary(exc)
                    print(f'::warning::{person["name"]}: could not read public posts ({failure_summary(exc)})', flush=True)
        ctx.state["checked_through"] = cursors
        ctx.state["unavailable"] = failures
        ctx.state["feed_errors"] = errors
        return records

    def normalize(self, ctx, record, config):
        return RawItem(title=record.title, original_url=record.url, source_type=config.source_type,
                       item_type=config.item_type, author=record.author_id, author_url=record.author_url,
                       body_text=record.content, published_at=record.source_published_date,
                       context_content=record.context_content, extra=record.extra)
