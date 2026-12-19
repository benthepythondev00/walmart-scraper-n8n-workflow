#!/usr/bin/env python3
"""Fetch public Apify Store metadata and write or check data/actor.json."""
from __future__ import annotations

import argparse
import json
import pathlib
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "actor.json"
API_URL = "https://api.apify.com/v2/acts/benthepythondev~walmart-scraper"
ACTOR_URL = "https://apify.com/benthepythondev/walmart-scraper"


def _event_price(event: dict) -> float | None:
    if "eventPriceUsd" in event:
        return event.get("eventPriceUsd")
    tiers = event.get("eventTieredPricingUsd") or {}
    free = tiers.get("FREE") or {}
    return free.get("tieredEventPriceUsd")


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _events(info: dict | None) -> list[dict]:
    if not info or info.get("pricingModel") != "PAY_PER_EVENT":
        return []
    out = []
    for name, event in ((info.get("pricingPerEvent") or {}).get("actorChargeEvents") or {}).items():
        out.append(
            {
                "event": name,
                "price_usd": _event_price(event),
                "title": event.get("eventTitle"),
                "is_one_time": bool(event.get("isOneTimeEvent")),
            }
        )
    return sorted(out, key=lambda row: row["event"])


def fetch_actor() -> dict:
    req = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "walmart-scraper-n8n-workflow/1.0", "X-IE-Probe": "1"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)["data"]

    now = datetime.now(timezone.utc)
    active = None
    upcoming = None
    for info in data.get("pricingInfos") or []:
        started = info.get("startedAt")
        if not started or info.get("pricingModel") != "PAY_PER_EVENT":
            continue
        when = _parse_dt(started)
        if when <= now:
            if active is None or when > active[0]:
                active = (when, info)
        elif upcoming is None or when < upcoming[0]:
            upcoming = (when, info)

    return {
        "actor": "benthepythondev/walmart-scraper",
        "actor_id": data.get("id"),
        "name": data.get("name"),
        "title": data.get("title"),
        "description": data.get("description"),
        "categories": data.get("categories") or [],
        "store_url": ACTOR_URL,
        "markdown_url": ACTOR_URL + ".md",
        "mcp_url": "https://mcp.apify.com/?tools=benthepythondev/walmart-scraper",
        "pricing_events": _events(active[1] if active else None),
        "upcoming_pricing": {
            "starts_at": upcoming[0].isoformat().replace("+00:00", "Z"),
            "events": _events(upcoming[1]),
        }
        if upcoming
        else None,
        "stats": {
            "total_runs": (data.get("stats") or {}).get("totalRuns"),
            "total_users": (data.get("stats") or {}).get("totalUsers"),
            "monthly_users": (data.get("stats") or {}).get("totalUsers30Days"),
        },
        "generated_from": API_URL,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    snapshot = fetch_actor()
    text = json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not OUT.is_file():
            print("missing data/actor.json")
            return 1
        current = json.loads(OUT.read_text(encoding="utf-8"))
        for key in (
            "actor", "actor_id", "name", "title", "description", "categories",
            "store_url", "markdown_url", "mcp_url", "pricing_events",
        ):
            if current.get(key) != snapshot[key]:
                print(f"drift in {key}: committed={current.get(key)!r} live={snapshot[key]!r}")
                return 1
        print(f"ok: {snapshot['title']} matches the committed snapshot ({snapshot['actor_id']})")
        return 0
    if args.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT}")
        return 0
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
