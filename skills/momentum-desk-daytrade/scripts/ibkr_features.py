#!/usr/bin/env python3
"""Turn IBKR connector market data into EP-analyzer events and intraday trade levels.

Inputs are the raw JSON responses of the read-only IBKR connector tools,
saved to files by the scan session:

- ``--snapshot-json``: one ``get_price_snapshot`` batch response (keys
  ``"<conid>@<exchange>"``) with fields last, prior_close, open, high, low,
  volume, change, top_status
- ``--daily-json``: ``{"<conid>": <get_price_history ONE_DAY bars, ~60 bars>}``
- ``--intraday-json``: ``{"<conid>": <get_price_history FIVE_MINS, period ONE_DAY>}``
- ``--candidates-json``: list of {symbol, conid, exchange, market, catalyst_type,
  headline, summary, event_date, sourceUrl}
- ``--extended-json`` (optional): ``{"<conid>": <get_price_history FIVE_MINS,
  period ONE_DAY, outside_rth true>}``. US pre-market (from 4:00am ET), IBKR
  overnight and after-hours bars. Required for ``--phase preopen`` on the US;
  in the open phase it adds the pre-market high/low as reference levels.

Phases (``--phase``, default ``auto`` = from the clock):
- ``preopen``: before the cash open. US levels come from the extended-hours
  bars (pre-market high breakout, stop under pre-market VWAP) and are only
  valid after the open. The ASX has no pre-market trading, so ASX names get a
  watch plan instead of levels.
- ``open``: after the open. Levels come from the 15-min opening range and VWAP.

Outputs:
- ``--events-out``: events JSON for stockbee-episodic-pivot-analyzer (offline)
- ``--levels-out``: per-symbol levels: opening range, VWAP, pace-adjusted
  relative volume, data status and suggested entry/stop/target1

Example:
  python3 ibkr_features.py --session asx --candidates-json work/cands.json \
      --snapshot-json work/snap.json --daily-json work/daily.json \
      --intraday-json work/intraday.json --audusd 0.67 \
      --events-out work/events.json --levels-out work/levels.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SESSIONS = {
    "asx": (ZoneInfo("Australia/Sydney"), time(10, 0), time(16, 0)),
    "us": (ZoneInfo("America/New_York"), time(9, 30), time(16, 0)),
}
# US pre-market starts 4:00am ET; IBKR overnight and after-hours bars before
# that still count as extended-hours context. The ASX has no pre-market.
PREMARKET_START = {"us": time(4, 0)}
# What "the market turns down" means, per market: this index ETF/index's own
# 5-min candle closing below its own VWAP.
MARKET_GAUGE = {"US": "QQQ's", "ASX": "the ASX 200's (XJO)"}
EXTENDED_LOOKBACK_H = 18  # back to the prior session's 4pm close (US)
CONFIRM_WINDOW_MIN = 30  # a pre-market plan must trigger within 30 min of the open
OPENING_RANGE_MIN = 15
MAX_CHASE_PCT = 2.0
MIN_STOP_PCT = 0.5
TARGET_R = 2.0


def fnum(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f != 0 else None


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_snapshot(entry: dict[str, Any] | None) -> dict[str, Any]:
    e = entry or {}

    def pick(key: str, inner: str) -> float | None:
        block = e.get(key)
        return fnum(block.get(inner)) if isinstance(block, dict) else None

    return {
        "last": pick("last", "price"),
        "prior_close": pick("prior-close", "priorClose"),
        "open": pick("open", "open"),
        "high": pick("high", "high"),
        "low": pick("low", "low"),
        "volume": pick("volume", "volume"),
        "change_pct": (e.get("change") or {}).get("change_pct")
        if isinstance(e.get("change"), dict)
        else None,
        "status": (e.get("top-status") or {}).get("status")
        if isinstance(e.get("top-status"), dict)
        else None,
    }


def parse_bars(resp: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Bars from an IBKR price-history response.

    Daily statistics only use close and volume, so a daily file may carry just
    ``time``, ``close`` and ``volume``; missing open/high/low then fall back to the
    close. Intraday files must keep all fields because levels use them.
    """
    if not isinstance(resp, dict) or not resp.get("time"):
        return []
    out = []
    for i, t in enumerate(resp["time"]):
        try:
            close = float(resp["close"][i])
            bar = {
                "t": parse_ts(t),
                "o": float(resp["open"][i]) if "open" in resp else close,
                "h": float(resp["high"][i]) if "high" in resp else close,
                "l": float(resp["low"][i]) if "low" in resp else close,
                "c": close,
                "v": float(resp["volume"][i]),
            }
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        out.append(bar)
    return out


def session_bounds(session: str, now: datetime) -> tuple[datetime, datetime]:
    tz, start, end = SESSIONS[session]
    local = now.astimezone(tz)
    open_dt = datetime.combine(local.date(), start, tzinfo=tz)
    close_dt = datetime.combine(local.date(), end, tzinfo=tz)
    return open_dt, close_dt


def session_fraction(session: str, now: datetime) -> float:
    open_dt, close_dt = session_bounds(session, now)
    total = (close_dt - open_dt).total_seconds()
    return max(0.0, min(1.0, (now - open_dt).total_seconds() / total))


def daily_stats(bars: list[dict[str, Any]], session_open: datetime) -> dict[str, Any]:
    prior = [b for b in bars if b["t"] < session_open - timedelta(hours=1)]
    vols = [b["v"] for b in prior[-50:]]
    closes = [b["c"] for b in prior]
    return {
        "avg_volume_50": sum(vols) / len(vols) if vols else None,
        "prior_close": closes[-1] if closes else None,
        "prior_20d_return_pct": (closes[-1] / closes[-21] - 1) * 100 if len(closes) > 20 else None,
    }


def intraday_levels(bars: list[dict[str, Any]], session_open: datetime) -> dict[str, Any]:
    today = [b for b in bars if b["t"] >= session_open - timedelta(minutes=5)]
    if not today:
        return {}
    or_bars = [b for b in today if b["t"] < session_open + timedelta(minutes=OPENING_RANGE_MIN)]
    or_bars = or_bars or today[:1]
    vol = sum(b["v"] for b in today)
    vwap = sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in today) / vol if vol else None
    return {
        "or_high": max(b["h"] for b in or_bars),
        "or_low": min(b["l"] for b in or_bars),
        "vwap": vwap,
        "session_high": max(b["h"] for b in today),
        "session_low": min(b["l"] for b in today),
        "session_open": today[0]["o"],
        "last": today[-1]["c"],
        "volume": vol,
    }


def extended_levels(
    bars: list[dict[str, Any]], session_open: datetime, session: str
) -> dict[str, Any]:
    """Pre-market (and overnight/after-hours) levels from outside-RTH bars before the open."""
    start = session_open - timedelta(hours=EXTENDED_LOOKBACK_H)
    ext = [b for b in bars if start <= b["t"] < session_open]
    if not ext:
        return {}
    pm_start = PREMARKET_START.get(session)
    pm = ext
    if pm_start is not None:
        tz = session_open.tzinfo
        pm_dt = datetime.combine(session_open.astimezone(tz).date(), pm_start, tzinfo=tz)
        pm = [b for b in ext if b["t"] >= pm_dt] or ext
    vol = sum(b["v"] for b in pm)
    vwap = (
        sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in pm) / vol
        if vol
        else sum(b["c"] for b in pm) / len(pm)
    )
    return {
        "pm_high": max(b["h"] for b in pm),
        "pm_low": min(b["l"] for b in pm),
        "pm_vwap": vwap,
        "pm_volume": vol,
        "pm_last": pm[-1]["c"],
        "pm_last_time": pm[-1]["t"],
        "ext_high": max(b["h"] for b in ext),
        "ext_low": min(b["l"] for b in ext),
    }


def tick(price: float, market: str) -> float:
    if market == "ASX":
        return 0.001 if price < 0.10 else (0.005 if price < 2.0 else 0.01)
    return 0.0001 if price < 1.0 else 0.01


def round_tick(price: float, market: str, up: bool) -> float:
    t = tick(price, market)
    steps = price / t
    steps = math.ceil(steps - 1e-9) if up else math.floor(steps + 1e-9)
    return round(steps * t, 4)


def suggest_levels(
    lv: dict[str, Any], last: float | None, market: str, target_r: float = TARGET_R
) -> dict[str, Any]:
    """Pick the long setup from where price sits against the opening range and VWAP.

    - Below the opening-range high: buy-stop one tick above it (breakout).
    - Up to MAX_CHASE_PCT above it and holding VWAP: buy now (continuation).
    - Further above it: limit order on a pullback to the OR high or just above VWAP.
    The stop goes one tick under VWAP (at least MIN_STOP_PCT below entry so one
    tick of noise cannot hit it); build_scan.py enforces the maximum stop and
    sizes the position so a stop-out costs the planned risk. Targets are R
    multiples: half off at 1R, the rest at ``target_r``.
    """
    out: dict[str, Any] = {"entry": None, "stop": None, "target1": None, "levelNote": ""}
    orh, vwap = lv.get("or_high"), lv.get("vwap")
    if orh is None or vwap is None or last is None:
        out["levelNote"] = "No intraday bars yet: levels need the opening range."
        return out
    if last <= vwap:
        out["levelNote"] = "Price below VWAP: no long setup."
        return out
    trigger = round_tick(orh + tick(orh, market), market, up=True)
    if last < trigger:
        entry, order, setup = trigger, "buy-stop", "15-min opening-range breakout"
        how = f"Buy-stop at {entry:g}: break above opening-range high {orh:g} while above VWAP"
    elif last <= trigger * (1 + MAX_CHASE_PCT / 100):
        entry = round_tick(last, market, up=True)
        order, setup = "market", "holding above the opening range"
        how = f"Buy now near {entry:g} while it holds above opening-range high {orh:g} and VWAP"
    else:
        entry = max(trigger, round_tick(vwap * 1.003, market, up=True))
        order, setup = "limit", "pullback after an extended open"
        ext = (last / trigger - 1) * 100
        out["levelNote"] = f"Extended {ext:.1f}% above the opening range: wait for the pullback."
        how = f"Limit buy at {entry:g} on a pullback that holds VWAP; do not chase {last:g}"
    vwap_stop = round_tick(vwap - tick(vwap, market), market, up=False)
    min_stop = round_tick(entry * (1 - MIN_STOP_PCT / 100), market, up=False)
    stop = min(vwap_stop, min_stop)
    risk = entry - stop
    if risk <= 0:
        out["levelNote"] = "No room between entry and VWAP for a stop."
        return out
    out.update(
        {
            "entry": entry,
            "stop": stop,
            "partial1R": round_tick(entry + risk, market, up=True),
            "target1": round_tick(entry + target_r * risk, market, up=True),
            "orderType": order,
            "entryTrigger": how,
            "invalidIf": (
                f"A 5-min candle closes below VWAP {round_tick(vwap, market, up=False):g} "
                f"(a wick below doesn't count), or {MARKET_GAUGE[market]} 5-min candle closes "
                "below its own VWAP"
            ),
            "exitVwap": round_tick(vwap, market, up=False),
            "setup": setup,
        }
    )
    return out


def clock(t: time) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d}"


def suggest_preopen_levels(
    pm: dict[str, Any],
    last: float | None,
    market: str,
    session: str,
    target_r: float = TARGET_R,
) -> dict[str, Any]:
    """Conditional long plan before the open, from pre-market bars.

    Entry is a buy-stop one tick above the pre-market high, valid only after the
    open (skip the first five minutes) and only while price holds above
    pre-market VWAP; the stop goes one tick under pre-market VWAP (at least
    MIN_STOP_PCT below entry). If price is already fading below pre-market VWAP,
    there is no long plan.
    """
    out: dict[str, Any] = {"entry": None, "stop": None, "target1": None, "levelNote": ""}
    _, open_t, _ = SESSIONS[session]
    open_s = clock(open_t)
    if market == "ASX" or not pm:
        out["levelNote"] = (
            "Pre-open: no pre-market trades to set levels from."
            if market != "ASX"
            else "ASX pre-open: no trading before 10:00."
        )
        out["watchPlan"] = (
            f"After the {open_s} open, mark the 15-min opening-range high; buy-stop one tick "
            "above it only while price holds above VWAP and the gap holds; skip it if it opens "
            "weak or fills the gap. The open scan confirms exact levels."
        )
        return out
    pmh, pmv = pm["pm_high"], pm["pm_vwap"]
    px = last or pm.get("pm_last")
    if px is None or pmv is None:
        out["levelNote"] = "No pre-market price."
        return out
    if px < pmv:
        out["levelNote"] = f"Fading below pre-market VWAP {pmv:.3f}: no long plan before the open."
        out["watchPlan"] = (
            f"Watch only: a long needs a reclaim of pre-market VWAP {pmv:.2f} after the open, "
            "then a break of the 15-min opening-range high."
        )
        return out
    trigger = round_tick(max(pmh, px) + tick(pmh, market), market, up=True)
    vwap_stop = round_tick(pmv - tick(pmv, market), market, up=False)
    min_stop = round_tick(trigger * (1 - MIN_STOP_PCT / 100), market, up=False)
    stop = min(vwap_stop, min_stop)
    risk = trigger - stop
    if risk <= 0:
        out["levelNote"] = "No room between the pre-market high and VWAP for a stop."
        return out
    open_dt = datetime.combine(datetime(2000, 1, 1).date(), open_t)
    by = clock((open_dt + timedelta(minutes=CONFIRM_WINDOW_MIN)).time())
    out.update(
        {
            "entry": trigger,
            "stop": stop,
            "partial1R": round_tick(trigger + risk, market, up=True),
            "target1": round_tick(trigger + target_r * risk, market, up=True),
            "orderType": "buy-stop",
            "entryTrigger": (
                f"After the {open_s} open only (skip the first 5 min): buy-stop at {trigger:g}, "
                f"a break of the pre-market high {pmh:g} while above VWAP"
            ),
            "invalidIf": (
                f"Cancel the order if it opens below pre-market VWAP {pmv:.2f} or hasn't broken "
                f"{pmh:g} by {by}; once in, sell if a 5-min candle closes below VWAP"
            ),
            "exitVwap": round(pmv, 2),
            "setup": "pre-market high breakout (confirm after the open)",
            "conditional": True,
        }
    )
    return out


def resolve_phase(phase: str, session: str, now: datetime) -> str:
    if phase != "auto":
        return phase
    open_dt, _ = session_bounds(session, now)
    return "preopen" if now < open_dt else "open"


def build(
    candidates: list[dict[str, Any]],
    snapshot: dict[str, Any],
    daily: dict[str, Any],
    intraday: dict[str, Any],
    session: str,
    now: datetime,
    audusd: float,
    target_r: float = TARGET_R,
    extended: dict[str, Any] | None = None,
    phase: str = "auto",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    open_dt, _ = session_bounds(session, now)
    phase = resolve_phase(phase, session, now)
    frac = session_fraction(session, now)
    extended = extended or {}
    events, levels = [], []
    for c in candidates:
        conid = str(c.get("conid", ""))
        key = next((k for k in snapshot if k.split("@")[0] == conid), None)
        snap = parse_snapshot(snapshot.get(key) if key else None)
        ds = daily_stats(parse_bars(daily.get(conid)), open_dt)
        lv = {} if phase == "preopen" else intraday_levels(parse_bars(intraday.get(conid)), open_dt)
        pm = extended_levels(parse_bars(extended.get(conid)), open_dt, session)
        market = str(c.get("market", "US")).upper()
        prior_close = snap["prior_close"] or ds["prior_close"]
        avg50 = ds["avg_volume_50"]
        if phase == "preopen":
            # Before the open the snapshot's last can be yesterday's close; the
            # newest extended-hours bar is the better price when it exists.
            last = pm.get("pm_last") or snap["last"]
            opn = last
            high, low = pm.get("pm_high"), pm.get("pm_low")
            volume = pm.get("pm_volume")
            pace = None
        else:
            last = snap["last"] or lv.get("last")
            opn = snap["open"] or lv.get("session_open")
            high = lv.get("session_high") or snap["high"]
            low = lv.get("session_low") or snap["low"]
            volume = snap["volume"] or lv.get("volume")
            pace = volume / (avg50 * frac) if (volume and avg50 and frac >= 0.02) else None
        rec: dict[str, Any] = {
            "symbol": c.get("symbol"),
            "event_date": c.get("event_date"),
            "catalyst_type": c.get("catalyst_type"),
            "headline": c.get("headline", ""),
            "summary": c.get("summary", ""),
        }

        def pct(a: float | None, b: float | None) -> float | None:
            return (a / b - 1) * 100 if a and b else None

        fx = audusd if market == "ASX" else 1.0
        fields = {
            "gap_pct": pct(opn, prior_close),
            "day_gain_pct": pct(last, prior_close),
            "volume": volume,
            "avg_volume_50": avg50,
            "volume_ratio_50": pace,
            "close": last,
            "high": high,
            "low": low,
            "prev_close": prior_close,
            "open": opn,
            "close_location_pct": (last - low) / (high - low) * 100
            if (last and high and low and high > low)
            else None,
            "risk_pct_to_low": pct(last, low) if last and low else None,
            "dollar_volume": volume * last * fx if volume and last else None,
            "prior_20d_return_pct": ds["prior_20d_return_pct"],
        }
        rec.update({k: round(v, 4) for k, v in fields.items() if v is not None})
        events.append(rec)
        lvl = {
            "symbol": c.get("symbol"),
            "conid": conid,
            "market": market,
            "dataStatus": snap["status"] or "UNKNOWN",
            "last": last,
            "priorClose": prior_close,
            "changePct": round(fields["day_gain_pct"], 2) if fields["day_gain_pct"] else None,
            "relVolPace": round(pace, 2) if pace else None,
            "orHigh": lv.get("or_high"),
            "orLow": lv.get("or_low"),
            "vwap": round(lv["vwap"], 4) if lv.get("vwap") else None,
            "sessionFraction": round(frac, 3),
            "phase": phase,
        }
        if pm:
            lvl.update(
                {
                    "pmHigh": pm["pm_high"],
                    "pmLow": pm["pm_low"],
                    "pmVwap": round(pm["pm_vwap"], 4),
                    "pmVolume": pm["pm_volume"],
                    "pmVolPctOfAvg": round(pm["pm_volume"] / avg50 * 100, 1) if avg50 else None,
                    "pmLastTime": pm["pm_last_time"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        if phase == "preopen":
            lvl.update(suggest_preopen_levels(pm, last, market, session, target_r))
        else:
            lvl.update(suggest_levels(lv, last, market, target_r))
            if pm and lvl.get("entry") and pm["pm_high"] > lvl["entry"]:
                lvl["levelNote"] = (
                    lvl["levelNote"]
                    + f" Pre-market high {pm['pm_high']:g} is above the entry: expect supply there."
                ).strip()
        if lvl["dataStatus"] not in ("REALTIME",):
            lvl["levelNote"] = (
                lvl["levelNote"] + " Data is not real-time; recheck levels."
            ).strip()
        levels.append(lvl)
    return {"events": events}, levels


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="IBKR market data -> EP events and trade levels")
    p.add_argument("--session", choices=sorted(SESSIONS), required=True)
    p.add_argument("--candidates-json", required=True)
    p.add_argument("--snapshot-json", required=True)
    p.add_argument("--daily-json", required=True)
    p.add_argument("--intraday-json")
    p.add_argument("--extended-json", help="FIVE_MINS bars with outside_rth true (pre-market)")
    p.add_argument("--phase", choices=["auto", "preopen", "open"], default="auto")
    p.add_argument("--audusd", type=float, default=0.67)
    p.add_argument("--target-r", type=float, default=TARGET_R, help="final target in R")
    p.add_argument("--now", help="ISO time; default now")
    p.add_argument("--events-out", required=True)
    p.add_argument("--levels-out", required=True)
    return p.parse_args(argv)


def load(path: str | None, default: Any) -> Any:
    if not path:
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
        cands = load(args.candidates_json, [])
        if isinstance(cands, dict):
            cands = cands.get("candidates", [])
        events, levels = build(
            cands,
            load(args.snapshot_json, {}),
            load(args.daily_json, {}),
            load(args.intraday_json, {}),
            args.session,
            now,
            args.audusd,
            args.target_r,
            extended=load(args.extended_json, {}),
            phase=args.phase,
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    Path(args.events_out).write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
    Path(args.levels_out).write_text(json.dumps(levels, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(levels)} symbols to {args.events_out} and {args.levels_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
