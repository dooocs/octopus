"""Inspect the public profile response only. No database, session cookies or media writes."""
import argparse
import re

import requests

from crawler.sources.fitness_photos import SUBSCRIPTIONS, failure_summary, instagram_summary, listing, page


def probe(accounts):
    failed = False
    for account in accounts:
        if not re.fullmatch(r"[a-z0-9_.]{1,30}", account) or account in (".", ".."):
            raise ValueError("Expected a public Instagram account name")
        profile = {"platform": "instagram", "account": account, "profile": f"https://www.instagram.com/{account}/"}
        try:
            doc = page(profile["profile"])
            print(f"@{account}: HTML received, {instagram_summary(doc, account)}")
            entries = list(listing(profile, doc=doc))
            newest = max((stamp for _, stamp in entries if stamp), default="unknown")
            print(f"@{account}: {len(entries)} photo entries, latest listed date={newest}")
        except Exception as exc:
            failed = True
            print(f"::warning::@{account}: {failure_summary(exc)}")
            if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 429:
                break
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", help="One account, without @")
    args = parser.parse_args()
    # Only the PR smoke test uses legacy fixtures. Scheduled collectors always read the database.
    accounts = [args.account.lower()] if args.account else [
        row["account"] for row in SUBSCRIPTIONS.values() if row["platform"] == "instagram"
    ][-2:]
    raise SystemExit(int(probe(accounts)))
