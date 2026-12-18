#!/usr/bin/env python3
"""Crypto features and levels for the Momentum Desk crypto scan (Kraken data).

Reads Kraken public market data (no key) for the most liquid USD pairs and
writes two files for ``build_scan.py``:

- ``--levels-out``: one levels record per coin (entry, stop, partial1R,
  target1, orderType, entryTrigger, invalidIf, setup) or a ``levelNote`` and
  ``watchPlan`` when there is no trade
- ``--candidates-out``: a candidate stub per coin with price, 24h change,
  setup and a suggested momentum score; add the catalyst from research

Two setups, both long only, on 1-hour bars:

- **Momentum breakout**: up at least 3% in 24h, above the 24h VWAP, within 2%
  of the 24h high and on above-normal volume. Buy-stop just above the 24h high,
  stop one tick under the 24h VWAP.
- **Dip reversal**: at least 10% below the 7-day high, 1h RSI(14) at or below
  30 within the last 12 hours, then a 1h close above the prior bar's high with
  RSI turning up. Buy-stop above the latest 1h high, stop one tick under the
  12-hour low.

Stops must be 0.5%-4% below entry (``build_scan.py`` rejects wider stops);
targets are 2R with half off at 1R.

Examples:
  python3 crypto_features.py --levels-out work/levels.json --candidates-out work/candidates.json
  python3 crypto_features.py --ohlc-json work/ohlc.json --levels-out ... --candidates-out ...
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

KRAKEN = "https://api.kraken.com/0/public"
# Kraken base asset names (XBT = BTC, XDG = DOGE) -> display symbol
UNIVERSE = {
    "XBT": "BTC", "ETH": "ETH", "SOL": "SOL", "XRP": "XRP", "XDG": "DOGE",
    "ADA": "ADA", "LINK": "LINK", "AVAX": "AVAX", "DOT": "DOT", "LTC": "LTC",
    "SUI": "SUI", "BCH": "BCH", "TRX": "TRX", "NEAR": "NEAR", "UNI": "UNI",
    "AAVE": "AAVE", "PEPE": "PEPE", "TAO": "TAO", "HBAR": "HBAR", "XLM": "XLM",
}  # fmt: skip
TOP_N = 12
MIN_STOP_PCT, MAX_STOP_PCT, TARGET_R = 0.5, 4.0, 2.0
BREAKOUT_MIN_CHANGE, BREAKOUT_NEAR_HIGH_PCT, BREAKOUT_MIN_VOL_RATIO = 3.0, 2.0, 1.2
DIP_MIN_DRAWDOWN, DIP_MAX_RSI, DIP_LOOKBACK_H = 10.0, 30.0, 12


def get_json(url: str, retries: int = 2) -> dict[str, Any]:
    last = ""
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                data = json.loads(r.read().decode())
            if data.get("error"):
                raise ValueError("; ".join(data["error"]))
            return data["result"]
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            last = str(exc)
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Kraken request failed: {last}")


def fetch_universe(quote: str = "USD", top_n: int = TOP_N) -> dict[str, list[list[Any]]]:
    """1h OHLC (last 720 bars) for the top_n universe pairs by 24h quote volume."""
    pairs = ",".join(f"{b}{quote}" for b in UNIVERSE)
    ticker = get_json(f"{KRAKEN}/Ticker?pair={pairs}")
    ranked = []
    for key, t in ticker.items():
        base = next((b for b in UNIVERSE if key.startswith(b) or key.startswith("X" + b)), None)
        if not base:
            continue
        ranked.append((float(t["v"][1]) * float(t["p"][1]), base))
    ranked.sort(reverse=True)
    out = {}
    for _, base in ranked[:top_n]:
        res = get_json(f"{KRAKEN}/OHLC?pair={base}{quote}&interval=60")
        bars = next(v for k, v in res.items() if k != "last")
        out[f"{UNIVERSE[base]}{quote}"] = bars
    return out


def parse(bars: list[list[Any]]) -> list[dict[str, float]]:
    """Kraken rows: [time, open, high, low, close, vwap, volume, count]."""
    return [
        {"t": float(b[0]), "o": float(b[1]), "h": float(b[2]), "l": float(b[3]),
         "c": float(b[4]), "vw": float(b[5]), "v": float(b[6])}
        for b in bars
    ]  # fmt: skip


def rsi(closes: list[float], n: int = 14) -> list[float | None]:
    """Wilder RSI; None until n+1 closes exist."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(closes)):
        if i > n:
            ag = (ag * (n - 1) + gains[i - 1]) / n
            al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def tick(price: float) -> float:
    """About five significant figures, like Kraken's price precision."""
    return 10 ** (math.floor(math.log10(price)) - 4) if price > 0 else 0.0001


def rnd(x: float, step: float, up: bool) -> float:
    q = (math.ceil if up else math.floor)(x / step - 1e-9 if up else x / step + 1e-9)
    return round(q * step, 10)


def features(bars: list[dict[str, float]]) -> dict[str, Any]:
    last24, last7d = bars[-24:], bars[-168:]
    prior7 = bars[-192:-24] if len(bars) >= 48 else bars[:-24]
    vol24 = sum(b["v"] for b in last24)
    avg_day = sum(b["v"] for b in prior7) / max(len(prior7) / 24, 1) if prior7 else None
    vwap = sum(b["vw"] * b["v"] for b in last24) / vol24 if vol24 else last24[-1]["c"]
    closes = [b["c"] for b in bars]
    r = rsi(closes)
    recent_r = [x for x in r[-DIP_LOOKBACK_H:] if x is not None]
    last = bars[-1]["c"]
    open24 = last24[0]["o"]
    high7 = max(b["h"] for b in last7d)
    return {
        "last": last,
        "change24h": (last / open24 - 1) * 100,
        "high24h": max(b["h"] for b in last24),
        "low24h": min(b["l"] for b in last24),
        "vwap24h": vwap,
        "high7d": high7,
        "drawdown7d": (last / high7 - 1) * 100,
        "rsi": r[-1],
        "rsiPrev": r[-2] if len(r) > 1 else None,
        "rsiMin12h": min(recent_r) if recent_r else None,
        "low12h": min(b["l"] for b in bars[-DIP_LOOKBACK_H:]),
        "prevHigh": bars[-2]["h"],
        "lastHigh": bars[-1]["h"],
        "volRatio": vol24 / avg_day if avg_day else None,
        "lastBarTime": datetime.fromtimestamp(bars[-1]["t"], timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }


def plan_levels(f: dict[str, Any], entry: float, stop: float) -> dict[str, Any] | None:
    risk = entry - stop
    if risk <= 0:
        return None
    stop_pct = risk / entry * 100
    if stop_pct < MIN_STOP_PCT:
        stop = rnd(entry * (1 - MIN_STOP_PCT / 100), tick(entry), up=False)
        risk = entry - stop
    elif stop_pct > MAX_STOP_PCT:
        return None
    t = tick(entry)
    return {
        "entry": entry,
        "stop": stop,
        "partial1R": rnd(entry + risk, t, up=True),
        "target1": rnd(entry + TARGET_R * risk, t, up=True),
        "orderType": "buy-stop",
    }


def suggest(symbol: str, f: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (levels record, candidate stub)."""
    lv: dict[str, Any] = {
        "symbol": symbol,
        "market": "CRYPTO",
        "dataStatus": "REALTIME",
        "levelNote": "",
        "lastBarTime": f["lastBarTime"],
        "vwap24h": float(f"{f['vwap24h']:.5g}"),
        "high24h": f["high24h"],
        "high7d": f["high7d"],
        "rsi": round(f["rsi"], 1) if f["rsi"] is not None else None,
        "volRatio": round(f["volRatio"], 2) if f["volRatio"] else None,
    }
    stub: dict[str, Any] = {
        "symbol": symbol,
        "name": symbol[:-3],
        "market": "CRYPTO",
        "broker": "Kraken",
        "priceAtScan": f["last"],
        "changePct": round(f["change24h"], 2),
        "momentum": 3,
        "catalyst": "",
    }
    last, t = f["last"], tick(f["last"])
    vol_ok = (f["volRatio"] or 0) >= BREAKOUT_MIN_VOL_RATIO
    near_high = last >= f["high24h"] * (1 - BREAKOUT_NEAR_HIGH_PCT / 100)
    breakout = f["change24h"] >= BREAKOUT_MIN_CHANGE and last >= f["vwap24h"] and near_high
    if breakout and vol_ok:
        entry = rnd(max(f["high24h"], last) + t, t, up=True)
        lv_plan = plan_levels(f, entry, rnd(f["vwap24h"] - t, t, up=False))
        if lv_plan:
            lv.update(lv_plan)
            lv.update(
                {
                    "setup": "24h-high breakout",
                    "entryTrigger": f"Buy-stop at {entry:g}: a break of the 24h high {f['high24h']:g} "
                    f"while above the 24h VWAP {f['vwap24h']:.5g}",
                    "invalidIf": f"Cancel if no break within 4 hours; once in, sell if a 1-hour "
                    f"candle closes below the 24h VWAP {f['vwap24h']:.5g}",
                }
            )
            stub.update({"setup": "momentum", "momentum": 5 if (f["volRatio"] or 0) >= 2 else 4})
            return lv, stub
        lv["levelNote"] = "Breakout, but the 24h VWAP is more than 4% below the entry."
        lv["watchPlan"] = "Wait for a pullback toward the 24h VWAP before chasing."
        stub["setup"] = "momentum"
        return lv, stub
    rsi_min = f["rsiMin12h"]
    dip = f["drawdown7d"] <= -DIP_MIN_DRAWDOWN and rsi_min is not None and rsi_min <= DIP_MAX_RSI
    if dip:
        turned = (
            last > f["prevHigh"]
            and f["rsi"] is not None
            and f["rsiMin12h"] is not None
            and f["rsi"] >= f["rsiMin12h"] + 5
        )
        stub["setup"] = "dip-reversal"
        if turned:
            entry = rnd(f["lastHigh"] + t, t, up=True)
            lv_plan = plan_levels(f, entry, rnd(f["low12h"] - t, t, up=False))
            if lv_plan:
                lv.update(lv_plan)
                lv.update(
                    {
                        "setup": "dip reversal (counter-trend)",
                        "entryTrigger": f"Buy-stop at {entry:g}: above the latest 1h high after a "
                        f"{abs(f['drawdown7d']):.0f}% drop from the 7-day high and RSI "
                        f"{f['rsiMin12h']:.0f} turning up",
                        "invalidIf": f"Cancel if no trigger within 3 hours; once in, sell if a "
                        f"1-hour candle closes below the 12h low {f['low12h']:g}",
                    }
                )
                stub["momentum"] = 4 if (f["volRatio"] or 0) >= 1.5 else 3
                return lv, stub
            lv["levelNote"] = "Dip turning up, but the 12h low is more than 4% below the entry."
        else:
            lv["levelNote"] = (
                f"Dip watch: {f['drawdown7d']:.1f}% from the 7-day high, RSI low "
                f"{f['rsiMin12h']:.0f}; no reversal yet."
            )
        lv["watchPlan"] = (
            f"Long only after a 1h close above {f['prevHigh']:g} (prior 1h high) with RSI "
            f"turning up; stop under the 12h low {f['low12h']:g}."
        )
        return lv, stub
    lv["levelNote"] = (
        f"No setup: {f['change24h']:+.1f}% in 24h, {f['drawdown7d']:.1f}% from the 7-day high."
    )
    return lv, stub


def build(ohlc: dict[str, list[list[Any]]]) -> tuple[list[dict], list[dict]]:
    levels, cands = [], []
    for symbol, raw in ohlc.items():
        bars = parse(raw)
        if len(bars) < 48:
            continue
        lv, stub = suggest(symbol, features(bars))
        levels.append(lv)
        cands.append(stub)
    order = {"momentum": 0, "dip-reversal": 1}
    cands.sort(key=lambda c: (order.get(c.get("setup"), 2), -abs(c["changePct"])))
    return levels, cands


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Momentum Desk crypto features (Kraken)")
    p.add_argument("--ohlc-json", help="offline input: {symbol: kraken 1h OHLC rows}")
    p.add_argument("--quote", default="USD")
    p.add_argument("--top", type=int, default=TOP_N)
    p.add_argument("--save-ohlc", help="write the fetched OHLC here")
    p.add_argument("--levels-out", required=True)
    p.add_argument("--candidates-out", required=True)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.ohlc_json:
            with open(args.ohlc_json, encoding="utf-8") as fh:
                ohlc = json.load(fh)
        else:
            ohlc = fetch_universe(args.quote, args.top)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"error: {exc} (allow api.kraken.com in the environment's network access)",
              file=sys.stderr)  # fmt: skip
        return 1
    if args.save_ohlc:
        with open(args.save_ohlc, "w", encoding="utf-8") as fh:
            json.dump(ohlc, fh)
    levels, cands = build(ohlc)
    with open(args.levels_out, "w", encoding="utf-8") as fh:
        json.dump(levels, fh, indent=2)
    with open(args.candidates_out, "w", encoding="utf-8") as fh:
        json.dump(cands, fh, indent=2)
    setups = [c["symbol"] for c in cands if c.get("setup")]
    print(f"wrote {len(levels)} coins; with a setup or watch: {', '.join(setups) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
