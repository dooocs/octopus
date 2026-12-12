from .. import DealError

HOST = "www.gamerpower.com"
ENDPOINT = "https://www.gamerpower.com/api/giveaways"


def parse(page):
    items = page.json()
    if (
        isinstance(items, dict)
        and items.get("status") == 0
        and "no" in str(items.get("status_message")).lower()
    ):
        items = []
    if not isinstance(items, list):
        raise DealError("invalid_schema", "parse", "GamerPower 应返回赠送活动数组")
    page.expect(True, "giveaways[]")
    for item in items:
        if not isinstance(item, dict) or "status" not in item:
            page.stats["invalid"] += 1
            continue
        if item["status"] != "Active":
            page.stats["expired"] += 1
            continue
        page.add(
            item.get("title"),
            item.get("gamerpower_url"),
            item.get("description"),
            kind="giveaway",
            benefit=item.get("type"),
            original=item.get("worth"),
            end=item.get("end_date"),
            deadline_text=item.get("end_date"),
            platforms=item.get("platforms"),
            conditions=item.get("instructions"),
            claim_url=item.get("open_giveaway_url"),
        )
