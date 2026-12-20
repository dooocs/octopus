"""Dependency-free Instagram local collection and window validation (Mac -> Supabase -> Octopus)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from time import sleep
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
IG_HANDLE = re.compile(r"[a-z0-9_.]{1,30}")
IG_POST_ID = re.compile(r"[\w-]{1,64}")
IG_DATE = re.compile(r"\bon ([A-Za-z]+ \d{1,2}, \d{4})", re.I)
IG_FOLLOWERS_META = re.compile(r"([\d,.]+)\s*([KMB])?\s+Followers\b", re.I)
PROFILE_HEADERS = {
    "User-Agent": "AmazingIndex/1.0 (+https://www.amazingindex.com/about)",
    "Accept": "text/html",
}


def stamp_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not dt.tzinfo:
        raise ValueError("missing timezone")
    return dt.astimezone(timezone.utc)


def trusted_instagram_image(url: str) -> bool:
    if not isinstance(url, str) or not url or len(url) > 2000:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(
        parts.hostname and parts.hostname.endswith((".cdninstagram.com", ".fbcdn.net"))
    )


def as_instagram_post(item: dict[str, Any], account: str, start: datetime, end: datetime) -> dict[str, Any]:
    """Validate an Instagram photo post submitted by the Mac collector."""
    if not IG_HANDLE.fullmatch(account) or account in (".", ".."):
        raise ValueError("invalid instagram account")
    post_id = str(item.get("post_id") or "")
    if not IG_POST_ID.fullmatch(post_id):
        raise ValueError("invalid instagram post_id")
    expected_source = f"https://www.instagram.com/{account}/p/{post_id}/"
    source = str(item.get("source") or "")
    if source.rstrip("/") != expected_source.rstrip("/"):
        raise ValueError("mismatched instagram source url")
    published_raw = str(item.get("published") or "")
    published_dt = stamp_utc(published_raw)
    if not start <= published_dt <= end:
        raise ValueError("instagram post outside window")
    caption = item.get("caption", "")
    if not isinstance(caption, str) or len(caption) > 50000:
        raise ValueError("invalid instagram caption")
    raw_photos = item.get("photos")
    if not isinstance(raw_photos, list) or not 1 <= len(raw_photos) <= 30:
        raise ValueError("invalid instagram photos")
    photos: list[dict[str, str]] = []
    for photo in raw_photos:
        if not isinstance(photo, dict):
            raise ValueError("invalid photo entry")
        url = str(photo.get("url") or "")
        if not trusted_instagram_image(url):
            raise ValueError("untrusted instagram image origin")
        alt = photo.get("alt", "")
        if not isinstance(alt, str) or len(alt) > 4000:
            raise ValueError("invalid photo alt")
        photos.append({"url": url, "alt": alt})
    return {
        "post_id": post_id,
        "source": expected_source,
        "published": published_dt.astimezone(SHANGHAI).isoformat(timespec="seconds"),
        "caption": caption,
        "photos": photos,
    }


def select_instagram_windows(
    local_windows: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    config_id: str | None,
    profiles: dict[str, dict[str, Any]],
    since_by_key: dict[str, datetime],
    until: datetime,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Select fresh, validated local Instagram windows per creator key."""
    if not config_id or not local_windows:
        return {}, {}
    now_utc = until.astimezone(timezone.utc)
    max_age = timedelta(hours=12)
    posts_by_key: dict[str, list[dict[str, Any]]] = {}
    covered_until: dict[str, str] = {}
    for window in local_windows:
        try:
            if window.get("kind") != "instagram" or window.get("config_id") != config_id:
                continue
            targets = window.get("targets")
            if not isinstance(targets, list) or len(targets) != 1:
                continue
            key = str(targets[0])
            person = profiles.get(key)
            if not person or person.get("platform") != "instagram" or key in covered_until:
                continue
            start = stamp_utc(window["start_at"])
            end = stamp_utc(window["end_at"])
            since = since_by_key[key].astimezone(timezone.utc)
            if not (now_utc - max_age <= end <= now_utc + timedelta(seconds=60)):
                continue
            if not (start <= since < end):
                continue
            items = window.get("items")
            if not isinstance(items, list):
                continue
            validated = [as_instagram_post(item, person["account"], start, end) for item in items]
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            print("::warning::Rejected invalid local Instagram window")
            continue
        posts_by_key[key] = [p for p in validated if since <= stamp_utc(p["published"]) <= end]
        covered_until[key] = end.astimezone(SHANGHAI).isoformat()
    if covered_until:
        ig_total = sum(1 for p in profiles.values() if p.get("platform") == "instagram")
        post_count = sum(len(v) for v in posts_by_key.values())
        print(f"Instagram local: creators={len(covered_until)}/{ig_total} posts={post_count}", flush=True)
    return posts_by_key, covered_until


class _IgHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.og_title = ""
        self.og_url = ""
        self.og_description = ""
        self.has_login_form = False
        self.json_scripts: list[str] = []
        self.links: list[tuple[str, list[str]]] = []
        self._in_json_script = False
        self._script_buf: list[str] = []
        self._current_href: str | None = None
        self._current_alts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "meta":
            prop = attr.get("property")
            if prop == "og:title" and attr.get("content"):
                self.og_title = attr["content"]
            elif prop == "og:url" and attr.get("content"):
                self.og_url = attr["content"]
            elif prop == "og:description" and attr.get("content"):
                self.og_description = attr["content"]
        elif tag == "form" and "/accounts/login" in (attr.get("action") or ""):
            self.has_login_form = True
        elif tag == "script" and (attr.get("type") or "").split(";", 1)[0].strip().lower() == "application/json":
            self._in_json_script = True
            self._script_buf = []
        elif tag == "a" and attr.get("href"):
            self._current_href = attr["href"]
            self._current_alts = []
        elif tag == "img" and self._current_href is not None:
            self._current_alts.append(attr.get("alt") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_json_script:
            self.json_scripts.append("".join(self._script_buf))
            self._in_json_script = False
            self._script_buf = []
        elif tag == "a" and self._current_href is not None:
            if self._current_alts:
                self.links.append((self._current_href, list(self._current_alts)))
            self._current_href = None
            self._current_alts = []

    def handle_data(self, data: str) -> None:
        if self._in_json_script:
            self._script_buf.append(data)


def _json_objects(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _json_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _json_objects(child)


def _public_media_objects(scripts: list[str], needle: str):
    for script in scripts:
        if needle not in script:
            continue
        try:
            data = json.loads(script)
        except ValueError:
            continue
        for item in _json_objects(data):
            if item.get("code") and item.get("media_type") and isinstance(item.get("user"), dict):
                yield item


def fetch_html(url: str) -> tuple[str, str]:
    """Fetch a public Instagram HTML page using stdlib urllib (inherits macOS system proxy)."""
    req = Request(url, headers=PROFILE_HEADERS)
    for attempt in range(2):
        try:
            with urlopen(req, timeout=22) as res:
                mime = (res.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if mime != "text/html":
                    raise ValueError(f"unexpected content type: {mime}")
                chunks = bytearray()
                while True:
                    chunk = res.read(64 * 1024)
                    if not chunk:
                        break
                    chunks.extend(chunk)
                    if len(chunks) > 6_000_000:
                        raise ValueError("public page exceeds size limit")
                return res.geturl(), bytes(chunks).decode("utf-8", errors="replace")
        except HTTPError as exc:
            if exc.code in (500, 502, 503, 504) and attempt == 0:
                sleep(3)
                continue
            raise
        except (URLError, TimeoutError):
            if attempt == 0:
                sleep(3)
                continue
            raise
    raise RuntimeError("unreachable")


def parse_profile_entries(account: str, final_url: str, html_text: str) -> dict[str, str | None]:
    parser = _IgHtmlParser()
    parser.feed(html_text)
    owned: dict[str, str | None] = {}
    for media in _public_media_objects(parser.json_scripts, account):
        if media["user"].get("username") == account and media["media_type"] in (1, 8) and media.get("taken_at"):
            owned[str(media["code"])] = datetime.fromtimestamp(media["taken_at"], timezone.utc).isoformat()
    if f"(@{account})" in parser.og_title.lower():
        pattern = re.compile(rf"/{re.escape(account)}/p/([\w-]+)/")
        for href, alts in parser.links:
            match = pattern.fullmatch(href)
            if match:
                alt = "".join(alts)
                date_match = IG_DATE.search(alt)
                day = datetime.strptime(date_match[1], "%B %d, %Y").date().isoformat() if date_match else None
                owned.setdefault(match[1], day)
    if not owned:
        path = urlsplit(final_url or "").path
        if path.startswith("/accounts/login") or parser.has_login_form:
            raise ValueError("Instagram profile: login page")
        if path.startswith(("/challenge/", "/checkpoint/")):
            raise ValueError("Instagram profile: verification required")
        raise ValueError(f"Instagram profile: no identifiable photo posts for {account}")
    return owned


def parse_post_page(account: str, post_id: str, html_text: str) -> dict[str, Any] | None:
    parser = _IgHtmlParser()
    parser.feed(html_text)
    expected_url = f"https://www.instagram.com/{account}/p/{post_id}/"
    if not parser.og_url:
        raise ValueError("Instagram post: missing canonical URL")
    if parser.og_url.rstrip("/") != expected_url.rstrip("/"):
        return None
    media = next(
        (m for m in _public_media_objects(parser.json_scripts, post_id)
         if m["code"] == post_id and m["user"].get("username") == account),
        None,
    )
    if not media or not media.get("taken_at") or "caption" not in media:
        raise ValueError("Instagram post: missing owner media, timestamp or caption")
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
    photos: list[dict[str, str]] = []
    for item in gallery:
        candidates = (item.get("image_versions2") or {}).get("candidates") or []
        if not candidates or not trusted_instagram_image(candidates[0].get("url", "")):
            return None
        photos.append({"url": candidates[0]["url"], "alt": str(item.get("accessibility_caption") or "")})
    published = datetime.fromtimestamp(media["taken_at"], SHANGHAI).isoformat(timespec="seconds")
    return {
        "post_id": post_id,
        "source": expected_url,
        "published": published,
        "caption": caption["text"] if caption else "",
        "photos": photos,
    }


def parse_profile_followers(account: str, html_text: str) -> int | None:
    """Extract follower count from a public Instagram profile HTML page."""
    parser = _IgHtmlParser()
    parser.feed(html_text)
    target = account.lower()
    for script in parser.json_scripts:
        if "follower_count" not in script and "edge_followed_by" not in script:
            continue
        try:
            data = json.loads(script)
        except ValueError:
            continue
        for obj in _json_objects(data):
            uname = str(obj.get("username") or "").lower()
            if uname != target:
                continue
            raw = obj.get("follower_count")
            if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
                return raw
            edge = obj.get("edge_followed_by")
            if isinstance(edge, dict) and isinstance(edge.get("count"), int) and edge["count"] >= 0:
                return edge["count"]
    if f"(@{target})" in parser.og_title.lower() or f"(@{target})" in parser.og_description.lower():
        match = IG_FOLLOWERS_META.search(parser.og_description)
        if match:
            value = float(match.group(1).replace(",", ""))
            unit = (match.group(2) or "").upper()
            mult = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(unit, 1)
            return int(round(value * mult))
    return None


def collect_instagram_local_with_meta(account: str, since: datetime, until: datetime) -> tuple[list[dict[str, Any]], int | None]:
    """Collect original photo posts and follower count for one public Instagram account in [since, until]."""
    final_url, profile_html = fetch_html(f"https://www.instagram.com/{account}/")
    entries = parse_profile_entries(account, final_url, profile_html)
    followers = parse_profile_followers(account, profile_html)
    since_utc = since.astimezone(timezone.utc)
    until_utc = until.astimezone(timezone.utc)
    since_day = since_utc.astimezone(SHANGHAI).date() - timedelta(days=1)
    posts: list[dict[str, Any]] = []
    for post_id, stamp in entries.items():
        if stamp:
            if len(stamp) == 10:
                if datetime.fromisoformat(stamp).date() < since_day:
                    continue
            else:
                dt = stamp_utc(stamp)
                if not since_utc <= dt <= until_utc:
                    continue
        _, post_html = fetch_html(f"https://www.instagram.com/p/{post_id}/")
        post = parse_post_page(account, post_id, post_html)
        if post and since_utc <= stamp_utc(post["published"]) <= until_utc:
            posts.append(as_instagram_post(post, account, since_utc, until_utc))
    return posts, followers


def collect_instagram_local(account: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """Collect original photo posts for one public Instagram account in [since, until]."""
    posts, _ = collect_instagram_local_with_meta(account, since, until)
    return posts
