"""Runtime roster for the two feed channels. Never accept an arbitrary fetch URL."""
from collections import Counter
import re

from infra.supabase import SupabaseTable


def active_creators(client, *, x=False):
    result = []
    while True:
        page = SupabaseTable(client, "octp_feed_creators").select({
            "select": "creator_key,platform,account,name,tag,profile_url,enrolled_at,lookback_hours",
            "platform": "eq.x" if x else "neq.x", "enabled": "eq.true",
            "order": "creator_key.asc", "limit": "200", "offset": str(len(result)),
        })
        result.extend(page)
        if len(page) < 200:
            return result


def fitness_profiles(rows):
    profiles = {}
    for row in rows:
        key, platform, account = row["creator_key"], row["platform"], row["account"]
        url = row["profile_url"]
        if platform == "sina":
            valid = re.fullmatch(r"https://www\.sina\.cn/media/[0-9]{1,20}", url)
        elif platform == "instagram":
            valid = (re.fullmatch(r"[a-z0-9_.]{1,30}", account) and account not in (".", "..")
                     and url == f"https://www.instagram.com/{account}/")
        else:
            sites = {"ameba": f"https://ameblo.jp/{account}/", "naver": f"https://blog.naver.com/{account}"}
            valid = re.fullmatch(r"[a-zA-Z0-9_-]+", account) and url == sites.get(platform)
        if not valid:
            raise ValueError(f"Invalid {platform} profile for {key}")
        profiles[key] = {"key": key, "platform": platform, "account": account, "profile": url,
                         "name": row["name"], "tag": row["tag"], "initial_lookback_hours": row["lookback_hours"]}
    return profiles


def configure_feed(client, config):
    """Resolve enabled accounts per run. Leave the channel's schedule and filters untouched."""
    slug = config.get("sub_source_type")
    if slug not in ("fitness_photo_creators", "x_feed_accounts"):
        return None
    rows = active_creators(client, x=slug == "x_feed_accounts")
    settings = config["input"]
    if slug == "x_feed_accounts":
        settings["source"] = {"watch_accounts": [r["account"] for r in rows]}
    else:
        settings["source"] = {"creators": [r["creator_key"] for r in rows]}
        settings["fetch"] = {**settings["fetch"], "enrolled_at": {r["creator_key"]: r["enrolled_at"] for r in rows}}
    return rows


def record_checks(client, rows, started, errors, counts):
    if not rows:
        return
    checks = [{"key": r["creator_key"], "error": errors.get(r["creator_key"]), "posts": counts.get(r["creator_key"], 0)}
              for r in rows]
    for check in checks:
        if (check["error"] or "").startswith("Instagram deferred"):
            check["deferred"] = True
    platforms = Counter(r["platform"] for r in rows)
    for platform, total in platforms.items():
        failed = sum(r["platform"] == platform and r["creator_key"] in errors for r in rows)
        deferred = sum(r["platform"] == platform and check.get("deferred", False)
                       for r, check in zip(rows, checks))
        prefix = "::warning::" if failed == total else ""
        print(f"{prefix}Feed {platform}: {total-failed}/{total} succeeded, {failed-deferred} failed, {deferred} deferred", flush=True)
    try:
        saved = client.rpc("octp_record_feed_checks", {"p_checked_at": started, "p_checks": checks})
        print(f"Recorded {saved} creator checks", flush=True)
    except Exception as exc:
        # Observability failures must not block dispatch of successfully archived posts.
        print(f"::warning::Feed status not recorded ({type(exc).__name__})", flush=True)
