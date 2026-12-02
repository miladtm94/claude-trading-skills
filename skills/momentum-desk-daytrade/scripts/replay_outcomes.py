#!/usr/bin/env python3
"""Replay a Momentum Desk scan against the session's 5-minute bars.

For every candidate with levels (picks and also-watched names alike) this walks
the bars after ``scannedAt`` and records what the plan would have done:

- Entry by order type: ``buy-stop`` fills when a bar trades at or above entry,
  ``limit`` fills when a bar trades at or below entry, ``market`` fills at the
  open of the first bar after the scan.
- Management as published: sell half at 1R and move the stop to entry, sell the
  rest at the target; whatever is left is closed at the last bar's close.
- When one bar touches both the stop and a profit level, the stop is assumed
  first (conservative). The fill bar is checked for the stop too.

Results are in R (multiples of the planned entry-to-stop risk) before fees, so
they compare across symbols and accounts. Use them to calibrate the rules over
weeks, never to judge one day.

Example:
  python3 replay_outcomes.py --scan-json work/scan.json \
      --intraday-json work/replay_bars.json --output work/outcomes.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def bars_from(resp: Any) -> list[dict[str, Any]]:
    if not isinstance(resp, dict) or not resp.get("time"):
        return []
    out = []
    for i, t in enumerate(resp["time"]):
        try:
            out.append(
                {
                    "t": parse_ts(t),
                    "o": float(resp["open"][i]),
                    "h": float(resp["high"][i]),
                    "l": float(resp["low"][i]),
                    "c": float(resp["close"][i]),
                }
            )
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda b: b["t"])


def replay(c: dict[str, Any], bars: list[dict[str, Any]], after: datetime) -> dict[str, Any]:
    entry, stop, target = c.get("entry"), c.get("stop"), c.get("target1")
    if None in (entry, stop, target) or entry <= stop or not bars:
        return {"result": "NO_DATA"}
    risk = entry - stop
    partial = c.get("partial1R") or entry + risk
    order = c.get("orderType") or "buy-stop"
    later = [b for b in bars if b["t"] > after]
    if not later:
        return {"result": "NO_DATA"}

    fill_i, fill_px = None, None
    for i, b in enumerate(later):
        if order == "market":
            fill_i, fill_px = i, b["o"]
        elif order == "limit" and b["l"] <= entry:
            fill_i, fill_px = i, min(entry, b["o"])
        elif order == "buy-stop" and b["h"] >= entry:
            fill_i, fill_px = i, max(entry, b["o"])
        if fill_i is not None:
            break
    if fill_i is None:
        return {"result": "NO_FILL", "r": 0.0}

    # R is measured against the planned risk; a gap fill changes the real risk.
    def r_at(px: float) -> float:
        return round((px - fill_px) / risk, 2)

    cur_stop, half_off, realised = stop, False, 0.0
    best = worst = fill_px
    for b in later[fill_i:]:
        best, worst = max(best, b["h"]), min(worst, b["l"])
        if b["l"] <= cur_stop:
            exit_px = min(cur_stop, b["o"]) if b["t"] > later[fill_i]["t"] else cur_stop
            part = 0.5 if half_off else 1.0
            realised += part * r_at(exit_px)
            res = "PARTIAL_THEN_STOP" if half_off else "STOP"
            return _out(res, realised, b, fill_px, later[fill_i], best, worst, risk)
        if not half_off and b["h"] >= partial:
            half_off, realised, cur_stop = True, 0.5 * r_at(partial), fill_px
        if half_off and b["h"] >= target:
            realised += 0.5 * r_at(target)
            return _out("TARGET", realised, b, fill_px, later[fill_i], best, worst, risk)
    last = later[-1]
    part = 0.5 if half_off else 1.0
    realised += part * r_at(last["c"])
    return _out("CLOSED_AT_END", realised, last, fill_px, later[fill_i], best, worst, risk)


def _out(res, realised, bar, fill_px, fill_bar, best, worst, risk) -> dict[str, Any]:
    return {
        "result": res,
        "r": round(realised, 2),
        "fillPrice": round(fill_px, 4),
        "fillTime": fill_bar["t"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exitTime": bar["t"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "maxFavR": round((best - fill_px) / risk, 2),
        "maxAdvR": round((worst - fill_px) / risk, 2),
    }


def replay_scan(scan: dict[str, Any], intraday: dict[str, Any]) -> dict[str, Any]:
    after = parse_ts(scan["scannedAt"])
    rows, by_grade = [], {}
    for c in scan.get("candidates", []):
        conid = str(c.get("conid") or "")
        bars = bars_from(intraday.get(conid) or intraday.get(c.get("symbol", "")))
        out = replay(c, bars, after)
        g = c.get("grade") or "rejected"
        rows.append({"symbol": c.get("symbol"), "grade": g, "rank": c.get("rank"), **out})
        if "r" in out and out["result"] != "NO_FILL":
            agg = by_grade.setdefault(g, {"trades": 0, "wins": 0, "totalR": 0.0})
            agg["trades"] += 1
            agg["wins"] += out["r"] > 0
            agg["totalR"] = round(agg["totalR"] + out["r"], 2)
    return {
        "scanId": scan.get("id"),
        "session": scan.get("session"),
        "scannedAt": scan.get("scannedAt"),
        "replayedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidates": rows,
        "byGrade": by_grade,
        "note": "R before fees; when one 5-min bar hits stop and target the stop is assumed first.",
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Replay a Momentum Desk scan on 5-minute bars")
    p.add_argument("--scan-json", required=True, help="scan document (build_scan.py output)")
    p.add_argument("--intraday-json", required=True, help="{conid: IBKR 5-min bars response}")
    p.add_argument("--output", required=True)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        scan = json.loads(Path(args.scan_json).read_text(encoding="utf-8"))
        scan = scan.get("data", scan) if "candidates" not in scan else scan
        intraday = json.loads(Path(args.intraday_json).read_text(encoding="utf-8"))
        out = replay_scan(scan, intraday)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    summary = ", ".join(f"{r['symbol']} {r['result']} {r.get('r', '')}" for r in out["candidates"])
    print(f"wrote {args.output}: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
