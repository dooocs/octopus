"""Collect public photo posts and publish the latest selection per enrolled creator."""
import argparse
import hashlib
import io
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from crawler.core.contracts import RunContext, ScraperConfig
from crawler.core.runner import run_config
from crawler.outputs import SupabaseOutput
from crawler.sources.fitness_photos import ASSETS, CREATORS, SHANGHAI, FitnessPhotos, photo_record, published
from infra.gateways.http_transport import http_get
from infra.gateways.oss import _get_bucket, media_url
from infra.supabase import CONFIG_TABLE, SupabaseRestClient, SupabaseTable, runtime_config_from_row

SLUG = "fitness_photo_creators"


def configuration(since):
    return {"name": "运动日常 · 照片", "scraper": "fitness_photos", "enabled": True, "source_type": "social",
            "sub_source_type": SLUG, "item_type": "post", "input_schema_version": 1,
            "input": {**FitnessPhotos.spec.default_input, "fetch": {"since": since}}}


def seed_rows(config, day):
    adapter = FitnessPhotos()
    typed = ScraperConfig.from_mapping(config)
    rows = []
    for key in typed.input.source["creators"]:
        item = adapter.normalize(RunContext(day), photo_record(CREATORS[key]), typed)
        item.scraper_slug = SLUG
        item.snapshot_date = day
        item.scraper_config_snapshot = typed.to_runtime_dict()
        rows.append(item.to_output_dict())
    return rows


def photo_bytes(row):
    person = CREATORS[row["author_id"]]
    if row["url"] == person["source"]:
        data = (ASSETS / person["image"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != Path(person["image"]).stem:
            raise ValueError("approved photo checksum mismatch")
        return data, person["width"], person["height"]
    with http_get(row["extra"]["photo_url"], stream=True, timeout=24, retries=1) as response:
        response.raise_for_status()
        if not response.headers.get("Content-Type", "").startswith("image/"):
            raise ValueError("invalid image response")
        data = io.BytesIO()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            data.write(chunk)
            if data.tell() > 12_000_000:
                raise ValueError("photo exceeds size limit")
    data.seek(0)
    with Image.open(data) as original:
        if min(original.size) < 120 or original.width * original.height > 36_000_000:
            raise ValueError("invalid photo dimensions")
        picture = ImageOps.exif_transpose(original).convert("RGB")
        picture.thumbnail((600, 720), Image.Resampling.LANCZOS)
        dest = io.BytesIO()
        picture.save(dest, format="WEBP", quality=82)
        return dest.getvalue(), picture.width, picture.height


def projection(row, image, width, height):
    meta = row["context_content"]
    key = row["author_id"]
    digest = hashlib.sha256(image).hexdigest()
    path = f"media/feed/fitness/{digest}.webp"
    stamp = row["source_published_date"]
    media = {"type": "photo", "url": media_url(path), "width": width, "height": height, **meta}
    post = {"id": f"fitness:{key}", "raw_item_ids": [row["id"]], "author": "fitness-" + key,
            "display_name": CREATORS[key]["name"], "avatar_url": None, "published_at": stamp, "updated_at": stamp,
            "url": row["url"], "text_original": row["content"], "text_zh": "", "media": [media],
            "content_hash": hashlib.sha256((row["content"] + digest).encode()).hexdigest(), "prompt_version": 1}
    return path, post


def newest(rows):
    ordered = sorted(rows, key=lambda r: published(r["source_published_date"]))
    return {r["author_id"]: r for r in ordered}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap", action="store_true", help="Install the subscriptions and approved first photos")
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
        return
    config = runtime_config_from_row(matches[0])
    day = now.date().isoformat()
    unavailable = []
    if args.bootstrap:
        rows = seed_rows(config, day)
    else:
        result = run_config(config, day)
        rows = result.rows
        SupabaseOutput(client).write(rows)
        unavailable = result.state.get("unavailable", [])
    table = SupabaseTable(client, "proc_feed_posts")
    current = {p["id"]: p for p in table.select({"select": "id,url,published_at", "id": "like.fitness:*", "limit": "100"})}
    candidates = []
    for key, row in newest(rows).items():
        existing = current.get("fitness:" + key)
        if existing and (args.bootstrap or published(existing["published_at"]) >= published(row["source_published_date"])):
            continue
        candidates.append(row)
    updated = 0
    errors = []
    for row in candidates:
        try:
            # Make the immutable photo available before exposing its URL on the site.
            image, width, height = photo_bytes(row)
            path, post = projection(row, image, width, height)
            bucket = _get_bucket()
            if bucket is None:
                raise RuntimeError("OSS is required to publish a photo")
            if not bucket.object_exists(path):
                bucket.put_object(path, image, headers={"Content-Type": "image/webp", "Cache-Control": "public, max-age=31536000, immutable"})
            if args.bootstrap:
                SupabaseOutput(client).write([row])
            table.upsert([post], on_conflict="id")
            updated += 1
        except Exception as exc:
            errors.append(row["author_id"])
            print(f'::error::{row["author_id"]}: publish failed ({type(exc).__name__}: {str(exc)[:200]})', flush=True)
    print(f"Published {updated} photo selections from {len(rows)} observations", flush=True)
    if unavailable:
        print(f"Unreadable profiles: {', '.join(unavailable)}", flush=True)
    if errors:
        raise RuntimeError("Could not publish photos for " + ", ".join(errors))
    if len(unavailable) == len(config["input"]["source"]["creators"]) and unavailable:
        raise RuntimeError("all public author timelines unavailable")


if __name__ == "__main__":
    main()
