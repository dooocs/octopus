"""Prepare recent native captions for display, including rows saved by older collectors."""
from datetime import datetime, timedelta
import os

from infra.gateways.llm import ChatClient
from processing.feed_translation import needs_translation, translate_text

# v2 is an archived original. v3 means its language was checked before display.
TRANSLATION_VERSION = 3


def is_native(post):
    media = post.get("media") or []
    return bool(media and media[0].get("body_format") in ("author_original", "author_title"))


def _caption_key(post):
    return post["text_original"], post["media"][0].get("channel_language") or ""


def translate_recent_fitness(table, now):
    start = now - timedelta(hours=24)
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
    for post in recent:
        if not post["id"].startswith(("fitness:", "fitness-post:")) or not is_native(post):
            continue
        if datetime.fromisoformat(post["published_at"]) > now:
            continue
        if post["prompt_version"] >= TRANSLATION_VERSION:
            cache[_caption_key(post)] = post["text_zh"]
        else:
            pending[(post["url"], post["content_hash"])] = post

    chat = None
    failed = set()
    prepared = skipped = reused = 0
    for (url, digest), post in pending.items():
        key = _caption_key(post)
        text, channel = key
        try:
            if key in cache:
                reused += 1
            elif not needs_translation(text, channel_language=channel):
                cache[key] = ""
                skipped += 1
            else:
                if chat is None:
                    chat = ChatClient.from_config({})
                cache[key] = translate_text(chat, text)
            # The immutable event and latest-post pointer share one conditional
            # update. A pointer moved to a new URL or an edited caption cannot be overwritten.
            table.update({
                "author": f"eq.{post['author']}", "url": f"eq.{url}", "content_hash": f"eq.{digest}",
                "prompt_version": f"lt.{TRANSLATION_VERSION}",
            }, {"text_zh": cache[key], "prompt_version": TRANSLATION_VERSION})
            prepared += 1
        except Exception as exc:
            failed.add(post["author"])
            print(f"::error::{post['author']}: could not prepare Chinese caption ({type(exc).__name__})", flush=True)
    print(f"Fitness captions: {prepared} prepared, {chat.usage.calls if chat else 0} translation calls, "
          f"{skipped} originals, {reused} cached. Jev key configured: {bool(os.getenv('TYPESAFE_API_KEY'))}", flush=True)
    return prepared, failed
