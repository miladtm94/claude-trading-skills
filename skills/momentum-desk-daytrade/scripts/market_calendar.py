#!/usr/bin/env python3
"""Is the ASX or US cash market open today, and when does its session start?

Scheduled scans call this first so a holiday run exits early instead of
publishing a stale scan. Dates come from the exchanges' own calendars:

- ASX: asx.com.au "ASX Trade calendar" (cash market), checked 18 Dec 2026
- US: nyse.com "Holidays & Trading Hours", checked 18 Dec 2026

Extend the tables each December when the exchanges publish the next year.
After the last listed year the script still answers (weekends only) and says
the holiday table needs updating.

Example:
  python3 market_calendar.py --market us
  python3 market_calendar.py --market asx --date 2026-12-28
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

MARKETS = {
    "asx": {
        "tz": ZoneInfo("Australia/Sydney"),
        "open": time(10, 0),
        "close": time(16, 0),
        "early_close": time(14, 10),
        "holidays": {
            "2026-01-01",
            "2026-01-26",
            "2026-04-03",
            "2026-04-06",
            "2026-06-08",
            "2026-12-25",
            "2026-12-28",
            "2027-01-01",
            "2027-01-26",
            "2027-03-26",
            "2027-03-29",
            "2027-06-14",
            "2027-12-27",
            "2027-12-28",
        },
        "early": {"2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31"},
        "last_year": 2027,
    },
    "us": {
        "tz": ZoneInfo("America/New_York"),
        "open": time(9, 30),
        "close": time(16, 0),
        "early_close": time(13, 0),
        "holidays": {
            "2026-01-01",
            "2026-01-19",
            "2026-02-16",
            "2026-04-03",
            "2026-05-25",
            "2026-06-19",
            "2026-07-03",
            "2026-09-07",
            "2026-11-26",
            "2026-12-25",
            "2027-01-01",
            "2027-01-18",
            "2027-02-15",
            "2027-03-26",
            "2027-05-31",
            "2027-06-18",
            "2027-07-05",
            "2027-09-06",
            "2027-11-25",
            "2027-12-24",
        },
        "early": {"2026-11-27", "2026-12-24", "2027-11-26"},
        "last_year": 2027,
    },
}


def status(market: str, day: date) -> dict:
    m = MARKETS[market]
    key = day.isoformat()
    closed_reason = None
    if day.weekday() >= 5:
        closed_reason = "weekend"
    elif key in m["holidays"]:
        closed_reason = "exchange holiday"
    early = key in m["early"]
    close_t = m["early_close"] if early else m["close"]
    out = {
        "market": market.upper(),
        "date": key,
        "open": closed_reason is None,
        "reason": closed_reason,
        "earlyClose": early and closed_reason is None,
        "sessionOpen": m["open"].strftime("%H:%M"),
        "sessionClose": close_t.strftime("%H:%M"),
        "timezone": str(m["tz"]),
    }
    if day.year > m["last_year"]:
        out["warning"] = f"Holiday table ends in {m['last_year']}: update market_calendar.py."
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ASX / US trading-day check")
    p.add_argument("--market", choices=sorted(MARKETS), required=True)
    p.add_argument("--date", help="YYYY-MM-DD in the exchange's own time zone; default today there")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    tz = MARKETS[args.market]["tz"]
    day = (
        date.fromisoformat(args.date)
        if args.date
        else datetime.now(timezone.utc).astimezone(tz).date()
    )
    print(json.dumps(status(args.market, day)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
