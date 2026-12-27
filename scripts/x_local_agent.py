"""Mac-only scheduler for local X and Instagram collection.

Uploads finished, validated windows to Supabase via the scoped device RPC; never
handles provider keys, admin tokens, or production progress cursors.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from crawler.sources.instagram_local import IG_HANDLE, as_instagram_post, collect_instagram_local_with_meta
from crawler.sources.x_local import CHINA, HANDLE, as_tweet, stamp

HOME = Path.home() / "Library/Application Support/OctopusX"
EGO = Path.home() / ".local/bin/ego-browser"
SCRIPT = Path(__file__).with_name("x_latest.mjs")
SPACE = "Octopus X local"
BATCH_PAUSE_SECONDS = 2.5
DAILY_PAUSE_SECONDS = 4.0
PHASE_PAUSE_SECONDS = 15.0
ENDPOINT = "https://spb-bp1i9c0v2h0d8a82.supabase.opentrust.net/rest/v1/rpc/octp_x_device"


def rpc(device, window=None):
    payload = json.dumps({"p_key": device["key"], "p_window": window}, ensure_ascii=False).encode()
    req = Request(ENDPOINT, payload, {"Content-Type": "application/json", "apikey": device["anon"],
                                     "Authorization": "Bearer " + device["anon"]})
    with urlopen(req, timeout=18) as res:
        data = json.load(res)
    if window is None:
        if not isinstance(data, list):
            raise ValueError("invalid plan")
    elif data != {"accepted": True}:
        raise ValueError("missing commit receipt")
    return data


def instagram_jobs(config, end):
    options = config.get("options") or {}
    creators = options.get("creators") or {}
    checked_through = options.get("checked_through") or {}
    global_since = stamp(options["since"]) if options.get("since") else end - timedelta(days=1)
    earliest_allowed = end - timedelta(days=29, hours=23)
    for creator_key in dict.fromkeys(config.get("accounts") or []):
        meta = creators.get(creator_key)
        if not isinstance(meta, dict):
            continue
        account = str(meta.get("account") or "").strip().lower()
        if not IG_HANDLE.fullmatch(account) or account in (".", ".."):
            continue
        start = global_since
        if meta.get("enrolled_at"):
            start = max(start, stamp(meta["enrolled_at"]) - timedelta(hours=int(meta.get("lookback_hours") or 0)))
        if checked_through.get(creator_key):
            start = max(start, stamp(checked_through[creator_key]))
        start = max(earliest_allowed, start - timedelta(seconds=1))
        if start >= end:
            continue
        window = {
            "version": config["version"],
            "config_id": config["config_id"],
            "kind": "instagram",
            "targets": [creator_key],
            "start_at": start.isoformat(),
            "end_at": end.isoformat(),
        }
        yield window, {"account": account}


def jobs(config, end):
    if config.get("scraper") == "fitness_photos":
        yield from instagram_jobs(config, end)
        return
    feed = config["scraper"] == "twitter_feed"
    options = config["options"]
    if feed:
        start = end - timedelta(hours=int(options.get("max_lookback_hours") or 24))
        if config.get("cursor_at"):
            start = max(start, stamp(config["cursor_at"]) -
                        timedelta(minutes=int(options.get("overlap_minutes") or 5), seconds=1))
    else:
        start = end - timedelta(days=int(options.get("max_age_days") or 2))
    if start >= end:
        return
    base = {"version": config["version"], "config_id": config["config_id"],
            "start_at": start.isoformat(), "end_at": end.isoformat()}
    accounts = list(dict.fromkeys(config["accounts"]))
    step = 8 if feed else 10
    for i in range(0, len(accounts), step):
        group = accounts[i:i + step]
        handles = [a.strip().lstrip("@") for a in group]
        if not all(HANDLE.fullmatch(a) for a in handles):
            continue
        clause = " OR ".join("from:" + a for a in handles)
        queries = [f"({clause}) -filter:replies -filter:nativeretweets"]
        if feed:  # Own replies are a separate search to preserve threads without pulling replies to others.
            threads = " OR ".join(f"(from:{a} to:{a})" for a in handles)
            queries.append(f"({threads}) filter:replies")
        yield base | {"targets": group, "kind": "feed" if feed else "account"}, queries
    if not feed:
        likes = int(config["filters"].get("min_likes") or 100)
        for keyword in dict.fromkeys(config["keywords"]):
            if not keyword.strip() or any(c in keyword for c in '"\n\r') or len(keyword) > 200:
                continue
            yield base | {"targets": [keyword], "kind": "keyword"}, [
                f'"{keyword}" lang:en min_faves:{likes} -filter:nativeretweets -filter:replies']


def make_plan(configs, now, schedule, limit):
    """Freeze a common end before the first query. The next run starts from the committed cursor."""
    local = now.astimezone(CHINA)
    end = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    if schedule == "instagram":
        selected = [c for c in configs if c.get("scraper") == "fitness_photos"]
    elif schedule == "feed":
        selected = [c for c in configs if c.get("slug") == "x_feed_accounts"]
    elif schedule == "daily":
        selected = [c for c in configs if c.get("scraper") in ("twitter_feed", "twitter_twscrape")
                    and c.get("slug") != "x_feed_accounts"]
    else:  # all
        selected = list(configs)
    pending = [job for c in selected for job in jobs(c, end)]
    if pending and schedule in ("feed", "daily"):
        hourly = schedule == "feed"
        offset = (local.toordinal() * 20 + local.hour if hourly else local.toordinal()) % len(pending)
        pending = pending[offset:] + pending[:offset]
    return pending[:limit]


class ManualCheck(Exception):
    pass


def browser(script):
    proc = subprocess.run([str(EGO), "nodejs"], input=script, text=True, capture_output=True, timeout=150)
    # Ego Lite can route console.log and the final task status to stderr.
    output = proc.stdout + "\n" + proc.stderr
    if proc.returncode or "user_control]" in output:
        raise ManualCheck("browser control unavailable")
    return output


def collect_instagram(window, payload):
    account = payload["account"]
    start, end = stamp(window["start_at"]), stamp(window["end_at"])
    items, followers = collect_instagram_local_with_meta(account, start, end)
    validated = [as_instagram_post(item, account, start, end) for item in items]
    out = window | {"items": validated, "complete": True}
    if isinstance(followers, int) and not isinstance(followers, bool) and followers >= 0:
        out["followers_count"] = followers
    return out


def collect(window, queries):
    if window["kind"] == "instagram":
        return collect_instagram(window, queries)
    job = window | {"queries": queries, "max_pages": 70, "seconds": 115}
    prefix = f"const SPACE={json.dumps(SPACE)},JOB={json.dumps(job)};\n"
    output = browser(prefix + SCRIPT.read_text())
    # JSON can contain literal Unicode line separators in tweet text.
    line = next((s for s in output.split("\n") if s.startswith("OCTP_RESULT ")), None)
    if not line:
        raise ManualCheck("missing browser report")
    result = json.loads(line.removeprefix("OCTP_RESULT "))
    if result.get("manual"):
        raise ManualCheck("login or verification")
    if result.get("complete") is not True:
        print("Skipped incomplete window:", result.get("reason"), result.get("detail") or "", window["targets"][:3], flush=True)
        return None
    failed = set(result["failed"])
    if failed:
        if window["kind"] == "keyword":
            return None
        targets = [a for a in window["targets"] if a.strip().lstrip("@").lower() not in failed]
        if not targets:
            return None
        window = window | {"targets": targets}
    allowed = None if window["kind"] == "keyword" else {a.strip().lstrip("@").lower() for a in window["targets"]}
    for item in result["items"]:
        as_tweet(item, allowed, stamp(window["start_at"]), stamp(window["end_at"]))
    return window | {"items": result["items"], "complete": True}


def flush(db, device, now):
    db.execute("delete from pending where expires < ?", (now.timestamp(),))
    db.commit()
    for key, payload in db.execute("select id, payload from pending order by expires").fetchall():
        try:
            rpc(device, json.loads(payload))
        except HTTPError as exc:
            if exc.code not in (400, 409):
                raise
            print("Rejected stale or invalid window", exc.code)
        else:
            print("Supabase confirmed", key[:10])
        db.execute("delete from pending where id=?", (key,))
        db.commit()


def run_phase(db, device, now, phase, limit, dry_run=False):
    plan = make_plan(rpc(device), now, phase, limit)
    print(now.isoformat(), phase, "planned", len(plan), flush=True)
    if dry_run or not plan:
        return
    minutes = {"feed": 14, "daily": 35, "instagram": 10, "all": 55}[phase]
    deadline = now + timedelta(minutes=minutes)
    pause_seconds = DAILY_PAUSE_SECONDS if phase == "daily" else BATCH_PAUSE_SECONDS
    used_browser = False
    try:
        for window, queries in plan:
            if datetime.now(timezone.utc) >= deadline:
                break
            if window["kind"] != "instagram":
                if used_browser and pause_seconds > 0:
                    time.sleep(pause_seconds)
                used_browser = True
            try:
                result = collect(window, queries)
            except (ValueError, TypeError, KeyError) as exc:
                print("Skipped invalid result:", window["kind"], window["targets"][:2], type(exc).__name__, exc, flush=True)
                continue
            except (HTTPError, URLError, TimeoutError) as exc:
                if window["kind"] == "instagram":
                    print("Skipped Instagram creator error:", window["targets"][0], type(exc).__name__, getattr(exc, "code", ""), flush=True)
                    continue
                raise
            if result is None:
                continue
            key = hashlib.sha256(json.dumps(window, sort_keys=True).encode()).hexdigest()
            print("Completed", window["kind"], len(result["targets"]), "targets", len(result["items"]), "posts", flush=True)
            with db:
                db.execute("insert or ignore into pending values(?,?,?)",
                           (key, json.dumps(result), stamp(window["end_at"]).timestamp() + 85 * 60))
            flush(db, device, datetime.now(timezone.utc))
    except (ManualCheck, subprocess.TimeoutExpired):
        (HOME / "paused").touch(mode=0o600)
        print("PAUSED: check Ego Lite before resuming", file=sys.stderr)
        raise
    except (URLError, TimeoutError):
        if used_browser:
            browser(f'const t=await useTaskSpace({json.dumps(SPACE)}); await t.finish({{keep:[]}})')
        raise
    else:
        if used_browser:
            browser(f'const t=await useTaskSpace({json.dumps(SPACE)}); await t.finish({{keep:[]}})')


def run(db, device, now, schedule, limit, dry_run=False):
    db.execute("create table if not exists pending(id text primary key,payload text,expires real)")
    db.execute("create table if not exists state(key text primary key,value text)")
    if not dry_run:
        flush(db, device, now)
    if schedule == "morning":
        phases = ("instagram", "feed", "daily")
        for idx, phase in enumerate(phases):
            if idx == 2 and not dry_run and PHASE_PAUSE_SECONDS > 0:
                time.sleep(PHASE_PAUSE_SECONDS)
            phase_now = now if dry_run else datetime.now(timezone.utc)
            run_phase(db, device, phase_now, phase, limit, dry_run=dry_run)
        if not dry_run:
            db.execute(
                "insert or replace into state values('last_morning_date',?)",
                (now.astimezone(CHINA).date().isoformat(),),
            )
            db.commit()
        return
    run_phase(db, device, now, schedule, limit, dry_run=dry_run)


def schedule_at(now):
    local = now.astimezone(CHINA)
    if local.hour == 5 and local.minute < 30:
        return "morning"
    if local.hour in (9, 12, 21) and local.minute < 30:
        return "feed"
    return None


def resolve_schedule(db, now):
    db.execute("create table if not exists state(key text primary key,value text)")
    local = now.astimezone(CHINA)
    today = local.date().isoformat()
    row = db.execute("select value from state where key='last_morning_date'").fetchone()
    morning_done = row is not None and row[0] == today
    slot = schedule_at(now)
    if slot == "morning":
        return "morning"
    if not morning_done and local.hour >= 5:
        return "morning"
    return slot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", choices=("morning", "feed", "daily", "instagram", "all"))
    parser.add_argument("--dry-run", action="store_true", help="Check plan access only; no reads or writes")
    parser.add_argument("--limit", type=int, default=60, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    os.umask(0o077)
    if (HOME / "paused").exists() and not args.dry_run:
        return
    now = datetime.now(timezone.utc)
    with (HOME / "agent.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with sqlite3.connect(HOME / "queue.db") as db:
            schedule = args.schedule or resolve_schedule(db, now)
            if not schedule:
                return
            device = json.loads((HOME / "device.json").read_text())
            run(db, device, now, schedule, args.limit, args.dry_run)


if __name__ == "__main__":
    try:
        main()
    except (ManualCheck, TimeoutError, subprocess.TimeoutExpired, URLError, ValueError) as error:
        print(datetime.now(CHINA).isoformat(), "Local collector unavailable", type(error).__name__,
              getattr(error, "code", ""), file=sys.stderr)
        sys.exit(1)
