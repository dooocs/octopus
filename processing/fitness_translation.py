"""Prepare recent native captions for display, including rows saved by older collectors."""
from datetime import datetime, timedelta
import os

from infra.gateways.llm import ChatClient
from processing.feed_translation import TRANSLATE_SYSTEM, needs_translation, translate_text

# v2 is an archived original. v3 means its language was checked before display.
TRANSLATION_VERSION = 3
TITLE_VERSION = 4
LOOKBACK_DAYS = 30
TITLE_SYSTEM = TRANSLATE_SYSTEM + (
    "这是一位运动博主的个人博客标题。请用中文读者在同一场景里会说的简短口语表达，"
    "按语境把外语名词句转成自然的中文动词句。日语日常叙事中的「事件」往往是出了状况或碰上插曲，"
    "避免机械套用同形汉字。忠实保留原标题的信息量和表情。"
)


def is_native(post):
    media = post.get("media") or []
    return bool(media and media[0].get("body_format") in ("author_original", "author_title"))


def _caption_key(post):
    meta = post["media"][0]
    return post["text_original"], meta["body_format"], meta.get("channel_language") or ""


def translate_recent_fitness(table, now, *, lookback_days=LOOKBACK_DAYS):
    start = now - timedelta(days=lookback_days)
    recent = []
    while True:
        page = table.select({
            "select": "id,author,url,content_hash,text_original,text_zh,prompt_version,media,published_at",
            "author": "like.fitness-*", "published_at": f"gt.{start.isoformat()}",
            "order": "id.asc", "limit": "100", "offset": str(len(recent)),
        })
        recent.extend(page)
        if len(page) < 100:
            break
    cache, pending = {}, {}
    # A partially updated pointer must not replace a newer cached decision
    # for the same immutable event.
    for post in sorted(recent, key=lambda row: row["prompt_version"]):
        if not post["id"].startswith(("fitness:", "fitness-post:")) or not is_native(post):
            continue
        if datetime.fromisoformat(post["published_at"]) > now:
            continue
        target_version = TITLE_VERSION if post["media"][0]["body_format"] == "author_title" else TRANSLATION_VERSION
        if post["prompt_version"] >= target_version:
            cache[_caption_key(post)] = post["text_zh"]
        else:
            pending[(post["url"], post["content_hash"])] = post, target_version

    chat = None
    failed = set()
    prepared = skipped = reused = 0
    for (url, digest), (post, target_version) in pending.items():
        key = _caption_key(post)
        text, body_format, channel = key
        try:
            if key in cache:
                reused += 1
            else:
                # A title-prompt upgrade changes wording, not the saved language decision.
                translate = (bool(post["text_zh"]) if post["prompt_version"] >= TRANSLATION_VERSION
                             else needs_translation(text, channel_language=channel))
                if translate:
                    if chat is None:
                        chat = ChatClient.from_config({})
                    system = TITLE_SYSTEM if body_format == "author_title" else TRANSLATE_SYSTEM
                    cache[key] = translate_text(chat, text, system=system)
                else:
                    cache[key] = ""
                    skipped += 1
            # The immutable event and latest-post pointer share one conditional
            # update. A pointer moved to a new URL or an edited caption cannot be overwritten.
            table.update({
                "author": f"eq.{post['author']}", "url": f"eq.{url}", "content_hash": f"eq.{digest}",
                "prompt_version": f"lt.{target_version}",
            }, {"text_zh": cache[key], "prompt_version": target_version})
            prepared += 1
        except Exception as exc:
            failed.add(post["author"])
            print(f"::error::{post['author']}: could not prepare Chinese caption ({type(exc).__name__})", flush=True)
    print(f"Fitness captions: {prepared} prepared, {chat.usage.calls if chat else 0} translation calls, "
          f"{skipped} originals, {reused} cached. Jev key configured: {bool(os.getenv('TYPESAFE_API_KEY'))}", flush=True)
    return prepared, failed
