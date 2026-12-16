"""Mac-only scheduler. Upload finished windows, never provider keys, sessions or progress cursors."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from crawler.sources.x_local import CHINA, HANDLE, as_tweet, stamp

HOME = Path.home() / "Library/Application Support/OctopusX"
EGO = Path.home() / ".local/bin/ego-browser"
SCRIPT = Path(__file__).with_name("x_latest.mjs")
SPACE = "Octopus X local"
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


def jobs(config, end):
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
    for i in range(0, len(accounts), 10):
        group = accounts[i:i+10]
        handles = [a.strip().lstrip("@") for a in group]
        if not all(HANDLE.fullmatch(a) for a in handles):
            continue
        clause = " OR ".join("from:" + a for a in handles)
        queries = [f"({clause}) -filter:replies -filter:nativeretweets"]
        if feed:  # Own replies are a separate search to preserve threads without buying all replies.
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
    hourly = schedule == "feed"
    end = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    pending = [job for c in configs if (c["slug"] == "x_feed_accounts") == hourly
               for job in jobs(c, end)]
    if pending:
        offset = (local.toordinal() * 20 + local.hour if hourly else local.toordinal()) % len(pending)
        pending = pending[offset:] + pending[:offset]
    return pending[:limit]


class ManualCheck(Exception):
    pass


def browser(script):
    proc = subprocess.run([str(EGO), "nodejs"], input=script, text=True, capture_output=True, timeout=120)
    # Ego Lite can route console.log and the final task status to stderr.
    output = proc.stdout + "\n" + proc.stderr
    if proc.returncode or "user_control]" in output:
        raise ManualCheck("browser control unavailable")
    return output


def collect(window, queries):
    job = window | {"queries": queries, "max_pages": 55, "seconds": 85}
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
        print("Skipped incomplete window:", result.get("reason"))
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


def run(db, device, now, schedule, limit, dry_run=False):
    db.execute("create table if not exists pending(id text primary key,payload text,expires real)")
    if not dry_run:
        flush(db, device, now)
    plan = make_plan(rpc(device), now, schedule, limit)
    print(now.isoformat(), schedule, "planned", len(plan))
    if dry_run or not plan:
        return
    deadline = now + timedelta(minutes=8 if schedule == "feed" else 25)
    try:
        for window, queries in plan:
            if datetime.now(timezone.utc) >= deadline:
                break
            try:
                result = collect(window, queries)
            except (ValueError, TypeError, KeyError) as exc:
                print("Skipped invalid browser result:", type(exc).__name__)
                continue
            if result is None:
                continue
            key = hashlib.sha256(json.dumps(window, sort_keys=True).encode()).hexdigest()
            print("Completed", window["kind"], len(window["targets"]), "targets", len(result["items"]), "posts")
            with db:
                db.execute("insert or ignore into pending values(?,?,?)",
                           (key, json.dumps(result), stamp(window["end_at"]).timestamp()+85*60))
            flush(db, device, datetime.now(timezone.utc))
    except (ManualCheck, subprocess.TimeoutExpired):
        (HOME/"paused").touch(mode=0o600)
        print("PAUSED: check Ego Lite before resuming", file=sys.stderr)
        raise
    except (URLError, TimeoutError):
        # A failed upload remains in SQLite. Leave no unattended logged-in search open.
        browser(f'const t=await useTaskSpace({json.dumps(SPACE)}); await t.finish({{keep:[]}})')
        raise
    else:
        browser(f'const t=await useTaskSpace({json.dumps(SPACE)}); await t.finish({{keep:[]}})')


def schedule_at(now):
    local = now.astimezone(CHINA)
    if local.hour == 0 and 10 <= local.minute < 20:
        return "daily"
    if (local.hour == 0 or local.hour >= 5) and 50 <= local.minute < 58:
        return "feed"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", choices=("feed", "daily"))
    parser.add_argument("--dry-run", action="store_true", help="Check plan access only; no X reads or writes")
    parser.add_argument("--limit", type=int, default=50, choices=range(1, 61), metavar="1..60")
    args = parser.parse_args()
    os.umask(0o077)
    now = datetime.now(timezone.utc)
    schedule = args.schedule or schedule_at(now)
    if not schedule or ((HOME/"paused").exists() and not args.dry_run):
        return
    with (HOME/"agent.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        device = json.loads((HOME/"device.json").read_text())
        with sqlite3.connect(HOME/"queue.db") as db:
            run(db, device, now, schedule, args.limit, args.dry_run)


if __name__ == "__main__":
    try:
        main()
    except (ManualCheck, TimeoutError, subprocess.TimeoutExpired, URLError, ValueError) as error:
        print(datetime.now(CHINA).isoformat(), "X local unavailable", type(error).__name__,
              getattr(error, "code", ""), file=sys.stderr)
        sys.exit(1)
