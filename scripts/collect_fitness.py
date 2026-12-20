"""Publish original photo posts and a latest-post pointer for each subscribed creator."""
import argparse
from collections import Counter
import hashlib
import io
import json
import os
from datetime import datetime

from PIL import Image

from crawler.core.contracts import RunContext, ScraperConfig
from crawler.core.runner import run_config
from crawler.outputs import SupabaseOutput
from crawler.sources.fitness_photos import (
    CREATORS, SHANGHAI, FitnessPhotos, photo_record, published, source_photo,
)
from infra.gateways.http_transport import http_get
from infra.feed_creators import configure_feed, fitness_profiles, record_checks
from infra.gateways.oss import _get_bucket, media_url
from infra.supabase import CONFIG_TABLE, SupabaseRestClient, SupabaseTable, runtime_config_from_row
from processing.fitness_translation import is_native, translate_recent_fitness

SLUG = "fitness_photo_creators"
IMAGE_FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
                 "WEBP": ("webp", "image/webp"), "GIF": ("gif", "image/gif"), "AVIF": ("avif", "image/avif")}
FORMATS_BY_MIME = {mime: extension for extension, mime in IMAGE_FORMATS.values()}
POST_COLUMNS = "id,raw_item_ids,author,display_name,avatar_url,published_at,updated_at,url,text_original,text_zh,media,content_hash,prompt_version"


def configuration(since):
    return {"name": "运动日常 · 照片", "scraper": "fitness_photos", "enabled": True, "source_type": "social",
            "sub_source_type": SLUG, "item_type": "post", "input_schema_version": 1,
            "input": {**FitnessPhotos.spec.default_input, "fetch": {"since": since}}}


def native_id(url):
    return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".html")


def raw_snapshot(config, person, post, day):
    typed = ScraperConfig.from_mapping(config)
    item = FitnessPhotos().normalize(RunContext(day), photo_record(person, post), typed)
    item.scraper_slug = SLUG
    item.snapshot_date = day
    item.scraper_config_snapshot = typed.to_runtime_dict()
    return item.to_output_dict()


def store_photo(bucket, photo, source_url):
    expected = photo.get("sha256")
    prefix = "media/feed/fitness/"
    if expected:
        extension = FORMATS_BY_MIME[photo["mime"]]
        key = f"{prefix}{expected}.{extension}"
        if bucket.object_exists(key):
            return {"type": "photo", "url": media_url(key), "width": photo["width"], "height": photo["height"], "alt": photo.get("alt", "")}
    headers = {"User-Agent": "AmazingIndex/1.0 (+https://www.amazingindex.com/about)"}
    if source_url.startswith("https://www.sina.cn/"):
        headers["Referer"] = source_url
    with http_get(photo["url"], headers=headers, stream=True, timeout=24, retries=2) as response:
        response.raise_for_status()
        data = io.BytesIO()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            data.write(chunk)
            if data.tell() > 20_000_000:
                raise ValueError("native photo exceeds size limit")
    payload = data.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    if expected and digest != expected:
        raise ValueError("native photo checksum mismatch")
    with Image.open(io.BytesIO(payload)) as original:
        width, height = original.size
        extension, mime = IMAGE_FORMATS[original.format]
        original.verify()
    key = f"{prefix}{digest}.{extension}"
    if not bucket.object_exists(key):
        bucket.put_object(key, payload, headers={"Content-Type": mime, "Cache-Control": "public, max-age=31536000, immutable"})
    return {"type": "photo", "url": media_url(key), "width": width, "height": height, "alt": photo.get("alt", "")}


def projection(row, media, profiles=CREATORS):
    meta = row["context_content"]
    # The first real attachment carries the post's source metadata in the existing feed schema.
    media = [{**media[0], **meta}, *media[1:]]
    key = row["author_id"]
    stamp = row["source_published_date"]
    text = row["content"] or ""
    digest = hashlib.sha256(json.dumps([text, media], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {"id": f"fitness-post:{key}:{native_id(row['url'])}", "raw_item_ids": [row["id"]],
            "author": "fitness-" + key, "display_name": profiles[key]["name"], "avatar_url": None,
            "published_at": stamp, "updated_at": stamp, "url": row["url"], "text_original": text,
            "text_zh": "", "media": media, "content_hash": digest, "prompt_version": 2}


def archive_row(row, client, bucket, profiles):
    photos = row["extra"]["photos"]
    media = [store_photo(bucket, photo, row["url"]) for photo in photos]
    post = projection(row, media, profiles)
    # Persist the source links and same-origin copies without saving expiring CDN delivery parameters.
    clean = {**row, "extra": {"media": [{k: m[k] for k in ("url", "width", "height", "alt")} for m in media]}}
    SupabaseOutput(client).write([clean])
    return post


def emit_changed(changed):
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print(f"changed={'true' if changed else 'false'}", file=f)


def latest_pointers(table):
    pointers = {}
    offset = 0
    while True:
        page = table.select({"select": POST_COLUMNS, "id": "like.fitness:*", "order": "id.asc",
                             "limit": "100", "offset": str(offset)})
        pointers.update((row["id"], row) for row in page)
        if len(page) < 100:
            return pointers
        offset += len(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap", action="store_true", help="Repair existing posts from their verified originals")
    args = parser.parse_args()
    client = SupabaseRestClient.from_env()
    configs = SupabaseTable(client, CONFIG_TABLE)
    matches = configs.select({"select": "*", "sub_source_type": f"eq.{SLUG}", "limit": "1"})
    now = datetime.now(SHANGHAI)
    if not matches:
        if not args.bootstrap:
            raise RuntimeError("fitness subscriptions are missing")
        matches = [configs.insert(configuration(now.isoformat()))]
    if not matches[0]["enabled"] or matches[0].get("archived_at"):
        print("Fitness subscription paused")
        emit_changed(False)
        return
    config = runtime_config_from_row(matches[0])
    roster = configure_feed(client, config)
    if not roster:
        print("No enabled fitness accounts")
        emit_changed(False)
        return
    profiles = fitness_profiles(roster)
    print(f"Active creator subscriptions: {len(profiles)}", flush=True)
    day = now.date().isoformat()
    table = SupabaseTable(client, "proc_feed_posts")
    pointers = latest_pointers(table)
    bucket = _get_bucket()
    if bucket is None:
        raise RuntimeError("OSS is required to publish original media")
    errors = set()
    unavailable = []
    state = client.fetch_scraper_state(config["id"])
    changed = False
    count = 0
    if args.bootstrap:
        for key in config["input"]["source"]["creators"]:
            pointer_id = "fitness:" + key
            existing = pointers.get(pointer_id)
            if existing and is_native(existing):
                continue
            try:
                # Only the original archive fixtures have a bootstrap post.
                if key not in CREATORS or "source" not in CREATORS[key]:
                    continue
                person = {**CREATORS[key], **profiles[key]}
                original = person
                if existing and existing["url"] != person.get("source"):
                    original = source_photo(person, native_id(existing["url"]))
                if not original or (existing and original["source"] != existing["url"]):
                    raise ValueError("could not verify current post")
                post = archive_row(raw_snapshot(config, person, original, day), client, bucket, profiles)
                table.upsert([{**post, "id": pointer_id}], on_conflict="id")
                count += 1
                changed = True
            except Exception as exc:
                errors.add(key)
                print(f"::error::{key}: could not restore original ({type(exc).__name__})", flush=True)
        print(f"Restored {count} original posts in place", flush=True)
    else:
        previous = dict(state.get("checked_through", {}))
        local_windows = ()
        if os.getenv("OCTP_X_LOCAL", "1") != "0" and config.get("id"):
            local_windows = client.read_x_windows(config["id"])
        result = run_config(
            config,
            day,
            state={"checked_through": dict(previous), "feed_profiles": profiles},
            local_windows=local_windows,
        )
        unavailable = result.state.get("unavailable", [])
        rows = sorted(result.rows, key=lambda x: (published(x["source_published_date"]), x["url"]))
        for row in rows:
            key = row["author_id"]
            pointer_id = "fitness:" + key
            event_id = f"fitness-post:{key}:{native_id(row['url'])}"
            try:
                existing = pointers.get(pointer_id)
                known = table.select({"id": f"eq.{event_id}", "select": POST_COLUMNS, "limit": "1"})
                saved = known[0] if known else existing
                if (saved and saved["url"] == row["url"] and is_native(saved)
                        and saved["text_original"] == (row["content"] or "")):
                    post = {**saved, "id": event_id}
                else:
                    post = archive_row(row, client, bucket, profiles)
                if not known or known[0]["content_hash"] != post["content_hash"]:
                    table.upsert([post], on_conflict="id")
                    count += int(not known)
                    changed = True
                # Repair the pointer even if a previous execution stopped after saving the event.
                if (not existing or (published(post["published_at"]), post["url"]) > (published(existing["published_at"]), existing["url"])
                        or (post["url"] == existing["url"] and post["content_hash"] != existing["content_hash"])):
                    pointer = {**post, "id": pointer_id}
                    table.upsert([pointer], on_conflict="id")
                    pointers[pointer_id] = pointer
                    changed = True
            except Exception as exc:
                errors.add(key)
                print(f"::error::{key}: could not publish original ({type(exc).__name__})", flush=True)
        cursors = {**previous, **{k: v for k, v in result.state["checked_through"].items() if k not in errors}}
        client.upsert_scraper_state({"scraper_config_id": config["id"], "state": {**state, "checked_through": cursors}})
        # Captured photos remain durable if translation fails. Each run retries
        # unfinished captions even when the author's upstream timeline is unavailable.
        prepared, caption_errors = translate_recent_fitness(table, datetime.now(SHANGHAI))
        changed = changed or bool(prepared)
        details = dict(result.state.get("feed_errors", {}))
        details.update({key: "Media or database write failed" for key in errors})
        details.update({author.removeprefix("fitness-"): "Caption processing failed" for author in caption_errors})
        record_checks(client, roster, now.isoformat(), details, Counter(row["author_id"] for row in rows))
        errors.update(caption_errors)
        print(f"Published {count} new original posts. Unavailable timelines: {', '.join(unavailable) or 'none'}", flush=True)
    emit_changed(changed)
    if errors or (unavailable and len(unavailable) == len(config["input"]["source"]["creators"])):
        raise RuntimeError("Some original posts could not be published" if errors else "All timelines unavailable")


if __name__ == "__main__":
    main()
