#!/usr/bin/env python3
"""Which Momentum Desk scan is this? One scheduled task per market calls this first.

Each market has a single scheduled task that fires several times a day. This
script turns the current time into the scan to run, so the task prompt can stay
the same for every run:

- ASX (Sydney time): before 10:00 -> ``pre`` (pre-open), 10:00-11:14 -> ``open``,
  later -> ``mid`` (midday, which also replays last night's US scans)
- US (New York time): before 9:30 -> ``pre`` (pre-market), 9:30-10:44 -> ``open``,
  later -> ``mid`` (mid-morning, which also replays today's ASX scans)
- Crypto (Sydney time, every day): before noon -> ``am``, noon-17:59 -> ``pm``,
  later -> ``eve``

It also checks the exchange calendar (``market_calendar.py``) and prints one
JSON object: whether to run, the session name, phase for ``ibkr_features.py`` /
``build_scan.py``, the scan document id (``scans/<exchange date>-<market>-<slot>``)
and whether to do the Step 0 replay.

Example:
  python3 session_slot.py --market us
  python3 session_slot.py --market asx --now 2026-12-17T23:40:00Z
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from market_calendar import status

SYDNEY = ZoneInfo("Australia/Sydney")
NEW_YORK = ZoneInfo("America/New_York")

STOCK = {
    "asx": {"tz": SYDNEY, "open": time(10, 0), "mid": time(11, 15), "label": "ASX"},
    "us": {"tz": NEW_YORK, "open": time(9, 30), "mid": time(10, 45), "label": "US"},
}
SLOT_NAME = {
    "asx": {"pre": "ASX pre-open", "open": "ASX open", "mid": "ASX midday"},
    "us": {"pre": "US pre-market", "open": "US open", "mid": "US mid-morning"},
}
CRYPTO_SLOTS = (("am", time(12, 0), "Crypto morning"), ("pm", time(18, 0), "Crypto afternoon"))


def slot_for(market: str, now: datetime) -> dict:
    syd_date = now.astimezone(SYDNEY).date().isoformat()
    if market == "crypto":
        t = now.astimezone(SYDNEY).time()
        slot, name = "eve", "Crypto evening"
        for key, until, label in CRYPTO_SLOTS:
            if t < until:
                slot, name = key, label
                break
        return {
            "market": "CRYPTO",
            "run": True,
            "slot": slot,
            "session": name,
            "phase": "open",
            "docId": f"scans/{syd_date}-crypto-{slot}",
            "replay": False,
            "exchangeTime": now.astimezone(SYDNEY).strftime("%Y-%m-%d %H:%M %Z"),
        }
    cfg = STOCK[market]
    local = now.astimezone(cfg["tz"])
    t = local.time()
    slot = "pre" if t < cfg["open"] else ("open" if t < cfg["mid"] else "mid")
    cal = status(market, local.date())
    out = {
        "market": cfg["label"],
        "run": cal["open"],
        "closedReason": cal["reason"],
        "earlyClose": cal["earlyClose"],
        "slot": slot,
        "session": SLOT_NAME[market][slot],
        "phase": "preopen" if slot == "pre" else "open",
        # Dated by the exchange's own trading day, so one session's three
        # scans share a date whatever the Sydney/New York daylight-saving gap.
        "docId": f"scans/{local.date().isoformat()}-{market}-{slot}",
        "replay": slot == "mid",
        "exchangeTime": local.strftime("%Y-%m-%d %H:%M %Z"),
    }
    if cal.get("warning"):
        out["warning"] = cal["warning"]
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pick the Momentum Desk scan for this run")
    p.add_argument("--market", choices=["asx", "us", "crypto"], required=True)
    p.add_argument("--now", help="ISO time (default: now)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    now = (
        datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        if args.now
        else datetime.now(timezone.utc)
    )
    print(json.dumps(slot_for(args.market, now)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
