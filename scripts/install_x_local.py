"""Stage an isolated user LaunchAgent for Mac local X and Instagram collection."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

from scripts.x_local_agent import EGO, HOME, rpc

LABEL = "com.amazingindex.octopus-x"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
ROOT = Path(__file__).resolve().parents[1]


def definition(python, limit):
    intervals = [{"Hour": h, "Minute": 45} for h in (0, *range(5, 24))]
    intervals.append({"Hour": 0, "Minute": 10})
    intervals.append({"Hour": 8, "Minute": 0})
    return {"Label": LABEL, "StartCalendarInterval": intervals,
            "ProgramArguments": [python, "-E", "-s", "-u", "-m", "scripts.x_local_agent", "--limit", str(limit)],
            "WorkingDirectory": str(HOME / "app"),
            "StandardOutPath": str(HOME / "agent.log"), "StandardErrorPath": str(HOME / "errors.log"),
            "ProcessType": "Background", "Umask": 63}


def stage(limit):
    os.umask(0o077)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if HOME.is_symlink() or HOME.stat().st_uid != os.getuid():
        raise RuntimeError("unsafe installation path")
    HOME.chmod(0o700)
    if PLIST.exists() and plistlib.loads(PLIST.read_bytes()).get("WorkingDirectory") != str(HOME / "app"):
        raise RuntimeError("unrelated existing agent")
    (HOME / "paused").touch(mode=0o600)
    cfg = HOME / "device.json"
    if not cfg.exists():
        anon = os.environ["SUPABASE_ANON_KEY"]
        payload = json.loads(base64.urlsafe_b64decode(anon.split(".")[1] + "=="))
        if payload.get("role") != "anon":
            raise ValueError("only a publishable anon credential may be installed")
        with cfg.open("x") as out:
            json.dump({"key": secrets.token_hex(32), "anon": anon}, out)
    cfg.chmod(0o600)
    digest = hashlib.sha256(json.loads(cfg.read_text())["key"].encode()).hexdigest()
    # Copy only the client and shared, dependency-free contracts. Never execute a changing checkout.
    for file in [
        "scripts/x_local_agent.py",
        "scripts/x_latest.mjs",
        "crawler/sources/x_local.py",
        "crawler/sources/instagram_local.py",
        "crawler/core/contracts.py",
    ]:
        target = HOME / "app" / file
        target.parent.mkdir(parents=True, exist_ok=True)
        (target.parent / "__init__.py").touch()
        shutil.copyfile(ROOT / file, target)
    (HOME / "app/crawler/__init__.py").touch()
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(definition(str(Path(sys.executable).resolve()), limit)))
    print("Staged, paused. Device SHA-256:", digest)


def activate():
    if not EGO.exists() or datetime.now().astimezone().utcoffset() != datetime.now(ZoneInfo("Asia/Shanghai")).utcoffset():
        raise RuntimeError("requires Ego Lite and a Mac configured for UTC+8")
    device = json.loads((HOME / "device.json").read_text())
    if not rpc(device):
        raise RuntimeError("no enabled local sources")
    domain = f"gui/{os.getuid()}"
    if not subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], capture_output=True).returncode:
        subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(PLIST)], check=True)
    subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], check=True, stdout=subprocess.DEVNULL)
    (HOME / "paused").unlink(missing_ok=True)
    print("Enabled", LABEL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["stage", "activate", "pause"])
    parser.add_argument("--limit", type=int, default=60, choices=range(1, 101), metavar="1..100")
    opts = parser.parse_args()
    if opts.operation == "stage":
        stage(opts.limit)
    elif opts.operation == "pause":
        (HOME / "paused").touch(mode=0o600)
    else:
        activate()
