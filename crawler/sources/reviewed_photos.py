"""Collect an editor-reviewed photo list. Each entry carries its publication rights."""
from urllib.parse import urlsplit

from crawler.core.contracts import ChannelSpec, RawItem, SourceAdapterBase, SourceRecord
from crawler.core.registry import register_adapter
from crawler.sources.spec_helpers import default_input, input_schema
from infra.gateways.oss import archive_media

PHOTO_FIELDS = ("src", "source_url", "caption", "credit", "license", "license_url")
ENTRY = {
    "type": "object", "required": list(PHOTO_FIELDS), "additionalProperties": False,
    "properties": {key: {"type": "string", "minLength": 1} for key in PHOTO_FIELDS},
}


REVIEWED_PHOTO_INPUT = input_schema(
    source={"slot": {"type": "string", "enum": ["portrait", "pet"]},
            "photos": {"type": "array", "maxItems": 500, "items": ENTRY}},
    fetch={"limit": {"type": "integer", "minimum": 1, "maximum": 40}},
)
REVIEWED_PHOTO_INPUT["properties"]["source"]["required"] = ["slot", "photos"]


@register_adapter
class ReviewedPhotoAdapter(SourceAdapterBase):
    spec = ChannelSpec(
        scraper="reviewed_photos", label="已授权茶歇图片", group="Editorial",
        default_source_type="editorial", default_item_type="photo", input_schema_version=1,
        input_schema=REVIEWED_PHOTO_INPUT,
        default_input=default_input(source={"slot": "pet", "photos": []}, fetch={"limit": 14}),
        description="从已核对使用权的摄影清单补充库存。每条保留原作、作者、许可及图片链接。",
    )

    def discover(self, ctx, config):
        source = config.input.source
        slot = source["slot"]
        seen = set(ctx.state.get("known_sources", []))
        limit = config.input.fetch.get("limit", 14)
        records = []
        for photo in source["photos"]:
            origin = photo["source_url"]
            if origin in seen:
                continue
            for field in ("src", "source_url", "license_url"):
                url = urlsplit(photo[field])
                if url.scheme != "https" or not url.hostname or url.username or url.password or url.port:
                    raise ValueError(f"Expected HTTPS {field} for {photo['caption']}")
            if urlsplit(photo["src"]).hostname not in {"upload.wikimedia.org", "thumb.wikimedia.org", "www.amazingindex.com"}:
                raise ValueError("Unapproved photo host")
            seen.add(origin)
            records.append(SourceRecord(identity=origin, url=origin, title=photo["caption"],
                                        author_id=photo["credit"], raw=photo,
                                        context_content={"slot": slot}))
            if len(records) == limit:
                break
        return records

    def enrich(self, ctx, records, config):
        for record in records:
            photo = record.raw
            # Dry preview reads the reviewed list only. The production sink accepts archived bytes.
            media = {"url": photo["src"]}
            if ctx.state.get("archive_photos"):
                media = archive_media(photo["src"], "media/daily-break")
                if not media or media.get("content_type") not in {"image/jpeg", "image/png", "image/webp"}:
                    raise RuntimeError(f"Could not archive photo: {record.url}")
            record.context_content.update({
                "src": media["url"], "source_url": record.url, "caption": record.title,
                "credit": photo["credit"], "license": photo["license"], "license_url": photo["license_url"],
            })
        return records

    def normalize(self, ctx, record, config):
        return RawItem(title=record.title, original_url=record.url, source_type=config.source_type,
                       item_type=config.item_type, author=record.author_id, body_text=record.title,
                       context_content=record.context_content)
