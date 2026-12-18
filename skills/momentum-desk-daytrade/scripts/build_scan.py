#!/usr/bin/env python3
"""Build a Momentum Desk scan document from researched candidates.

Combines web-researched candidates with the stockbee-episodic-pivot-analyzer
report (catalyst quality + Day 1 state), the optional crypto-regime-analyzer
report, and the AU fee-aware planner. Applies the hard filters, ranks at most
three setups, and writes one JSON document ready for the Momentum Desk
``scans/<date>-<session>`` path.

Example:
  python3 build_scan.py --session "US pre-market + crypto" \
      --market-json work/market.json --candidates-json work/candidates.json \
      --ep-report reports/stockbee_episodic_pivot_*.json \
      --crypto-regime-json reports/crypto_regime_*.json \
      --settings-json work/settings.json --output work/scan.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from md_core import GRADE_RISK, STATE_PRIORITY, Settings, plan_trade  # noqa: E402

MARKETS = {"ASX": "ASX", "US": "US", "CRYPTO": "Crypto"}
DEFAULT_BROKER = {"ASX": "Betashares", "US": "IBKR", "Crypto": "Kraken"}
EP_STATE_NOTE = {
    "DAY1_WATCH": "EP analyzer: DAY1_WATCH (half size).",
    "DELAYED_EP_WATCH": "EP analyzer: DELAYED_EP_WATCH - only the pullback entry is valid.",
    "CATALYST_WATCH": "EP analyzer: CATALYST_WATCH - price/volume has not confirmed the news.",
    "REJECT": "EP analyzer: REJECT - catalyst or price action weak.",
}
GRADE_LABEL = {"A": "full size", "B": "half size", "C": "paper only"}
CRYPTO_MIN_REGIME = 40.0
MAX_RANKED = 3


def load_json(path: str | None) -> Any:
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def num(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def broker_key(candidate: dict[str, Any]) -> str:
    market = candidate["market"]
    if market == "Crypto":
        return "kraken"
    if market == "US":
        return "ibkr-us"
    return "betashares" if "beta" in str(candidate.get("broker", "")).lower() else "ibkr-asx"


def ep_index(report: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(report, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in report.get("results", []):
        sym = str(row.get("symbol", "")).upper()
        if sym and (
            sym not in out
            or STATE_PRIORITY.get(row.get("state"), 9)
            < STATE_PRIORITY.get(out[sym].get("state"), 9)
        ):
            out[sym] = row
    return out


def crypto_regime(report: Any) -> tuple[float | None, str | None]:
    if not isinstance(report, dict):
        return None, None
    comp = report.get("composite") or {}
    return num(comp.get("score")), comp.get("zone")


def normalise(c: dict[str, Any]) -> dict[str, Any]:
    c = dict(c)
    c["symbol"] = str(c.get("symbol", "")).strip().upper()
    c["market"] = MARKETS.get(str(c.get("market", "")).strip().upper(), "US")
    c.setdefault("broker", DEFAULT_BROKER[c["market"]])
    c.setdefault("timeStopMin", 90)
    url = c.get("sourceUrl")
    if url is not None and not (isinstance(url, str) and url.startswith("https://")):
        c["sourceUrl"] = None
    for key in (
        "priceAtScan",
        "changePct",
        "relVol",
        "momentum",
        "entry",
        "stop",
        "target1",
        "partial1R",
    ):
        if key in c:
            c[key] = num(c[key])
    if c.get("target1") is None and num(c.get("target")) is not None:
        c["target1"] = num(c.get("target"))
    c.pop("target", None)
    return c


def hard_rejection(
    c: dict[str, Any], regime: float | None, s: Settings
) -> tuple[str | None, dict[str, Any] | None]:
    """Reasons that remove a setup entirely (never shown as a pick, not even on paper)."""
    if c.get("rejectReason"):
        return c["rejectReason"], None
    change, price = c.get("changePct"), c.get("priceAtScan")
    if change is not None and change > 20:
        return f"Up {change:.0f}% already: chasing risk (max 20%).", None
    if price is not None and (
        (c["market"] == "US" and price < 5) or (c["market"] == "ASX" and price < 0.5)
    ):
        return "Penny stock: below the minimum price.", None
    if c["market"] == "Crypto" and regime is not None and regime < CRYPTO_MIN_REGIME:
        return f"Crypto regime risk-off (score {regime:.0f}/100).", None
    if c.get("momentum") is not None and c["momentum"] < 3:
        return f"Momentum {c['momentum']:.0f}/5 is below 3.", None
    if None in (c.get("entry"), c.get("stop"), c.get("target1")):
        return c.get("levelNote") or "No entry/stop/target levels.", None
    plan = plan_trade(broker_key(c), c["entry"], c["stop"], c["target1"], s, symbol=c["symbol"])
    if plan.verdict == "SKIP":
        return plan.fails[0], plan.to_dict()
    return None, plan.to_dict()


EXIT_RULES = {
    # chart for early-exit closes, market gauge, trailing candle, last exit time
    "US": ("5-min", "QQQ's 5-min candle", "15-min", "3:45pm New York"),
    "ASX": ("5-min", "the ASX 200 (XJO) 5-min candle", "15-min", "3:45pm Sydney"),
    "Crypto": ("1-hour", "BTC's 1-hour candle", "1-hour", None),
}


def exit_plan(c: dict[str, Any]) -> dict[str, str]:
    """Mechanical exit rules for one setup: what to watch, on which chart, and when."""
    chart, gauge, trail, last_exit = EXIT_RULES.get(c["market"], EXIT_RULES["US"])
    vwap = c.get("exitVwap")
    vwap_txt = f"{vwap:g}" if isinstance(vwap, (int, float)) else "VWAP"
    vwap_name = "24h VWAP" if c["market"] == "Crypto" else "VWAP"
    t = c.get("timeStopMin", 90)
    time_rule = (
        f"Not at {c['partial1R']:g} within 12 hours: sell. Never hold past 24 hours."
        if c["market"] == "Crypto"
        else f"Not at {c['partial1R']:g} within {t:.0f} min of entry: sell all. "
        f"Sell anything left by {last_exit}; no overnight holds."
    )
    return {
        "chart": chart,
        "stop": f"Stop order at {c['stop']:g}, placed as soon as you're filled.",
        "early": (
            f"Sell everything if a {chart} candle closes below {vwap_txt} ({vwap_name}); "
            f"a wick below that recovers doesn't count. Also sell if {gauge} closes below its "
            f"own {vwap_name}."
        ),
        "partial": f"At {c['partial1R']:g} (1R): sell half and move the stop on the rest to "
        f"{c['entry']:g} (your entry).",
        "trail": f"Then raise the stop to the low of each finished {trail} candle; never lower it.",
        "target": f"Sell the rest at {c['target1']:g}.",
        "time": time_rule,
    }


def grade(
    c: dict[str, Any],
    ep: dict[str, Any] | None,
    plan: dict[str, Any],
    ep_report_present: bool,
    mood: str | None,
    regime_measured: bool = True,
) -> tuple[str, list[str]]:
    """A = take at full risk, B = half risk, C = paper only. Returns grade and why."""
    caps: list[tuple[str, str]] = []
    if c["market"] != "Crypto":
        state = ep.get("state") if ep else None
        if ep is None:
            if ep_report_present:
                caps.append(("C", "Not scored by the EP analyzer."))
            else:
                caps.append(("B", "No EP analyzer check."))
        elif state == "DAY1_WATCH":
            caps.append(("B", EP_STATE_NOTE[state]))
        elif state == "DELAYED_EP_WATCH":
            pullback = c.get("orderType") == "limit"
            caps.append(("B" if pullback else "C", EP_STATE_NOTE[state]))
        elif state != "ACTIONABLE_DAY1":
            caps.append(("C", EP_STATE_NOTE.get(state, f"EP analyzer state {state}.")))
    if c["market"] == "Crypto" and not regime_measured:
        caps.append(("B", "Crypto regime not measured."))
    if c.get("momentum") is not None and c["momentum"] < 4:
        caps.append(("B", f"Momentum {c['momentum']:.0f}/5."))
    if plan.get("verdict") == "CAUTION":
        caps.append(("B", plan["warns"][0] if plan.get("warns") else "Plan verdict CAUTION."))
    if c.get("dataStatus") not in (None, "REALTIME"):
        caps.append(("B", "Prices are delayed."))
    if str(mood or "").lower() == "risk-off":
        caps.append(("B", "Market is risk-off."))
    g = max([cap for cap, _ in caps] + ["A"])
    return g, [why for cap, why in caps]


LEVEL_FIELDS = (
    "entry",
    "stop",
    "target1",
    "partial1R",
    "orderType",
    "entryTrigger",
    "invalidIf",
    "setup",
)


def merge_levels(candidates: list[dict[str, Any]], levels: Any) -> list[dict[str, Any]]:
    """Fill candidates from ibkr_features.py levels; researched values win."""
    if not isinstance(levels, list):
        return candidates
    by_sym = {str(lv.get("symbol", "")).upper(): lv for lv in levels if isinstance(lv, dict)}
    out = []
    for c in candidates:
        c = dict(c)
        lv = by_sym.get(str(c.get("symbol", "")).upper())
        if lv:
            for key in LEVEL_FIELDS:
                if c.get(key) in (None, "") and lv.get(key) not in (None, ""):
                    c[key] = lv[key]
            for src, dst in (
                ("last", "priceAtScan"),
                ("changePct", "changePct"),
                ("relVolPace", "relVol"),
            ):
                if c.get(dst) is None and lv.get(src) is not None:
                    c[dst] = lv[src]
            c["dataStatus"] = lv.get("dataStatus")
            for key in (
                "watchPlan",
                "conditional",
                "phase",
                "pmHigh",
                "pmLow",
                "pmVwap",
                "pmVolPctOfAvg",
                "exitVwap",
                "vwap24h",
            ):
                if lv.get(key) is not None and c.get(key) is None:
                    c[key] = lv[key]
            if lv.get("conid") and not c.get("conid"):
                c["conid"] = lv["conid"]
            if lv.get("levelNote"):
                c["levelNote"] = lv["levelNote"]
        out.append(c)
    return out


def build(
    session: str,
    market: dict[str, Any],
    candidates: list[dict[str, Any]],
    s: Settings,
    ep_report: Any = None,
    regime_report: Any = None,
    scanned_at: str | None = None,
    no_trade_reason: str | None = None,
    notes: str = "",
    levels: Any = None,
    phase: str = "open",
) -> dict[str, Any]:
    candidates = merge_levels(candidates, levels)
    eps = ep_index(ep_report)
    regime, zone = crypto_regime(regime_report)
    mood = (market or {}).get("mood")
    passed, rejected = [], []
    for raw in candidates:
        c = normalise(raw)
        if not c["symbol"]:
            continue
        ep = eps.get(c["symbol"])
        if ep:
            c["epState"] = ep.get("state")
            c["epType"] = ep.get("ep_type")
            c["epScore"] = num(ep.get("composite_score"))
        reason, plan = hard_rejection(c, regime, s)
        if reason:
            if plan:
                c["plan"] = plan_summary(plan)
            c["rank"], c["grade"], c["rejectReason"] = None, None, reason
            rejected.append(c)
            continue
        g, why = grade(c, ep, plan, bool(eps), mood, regime_measured=regime is not None)
        sized = sized_plan(c, s, g)
        if sized["verdict"] == "SKIP" and g != "C":
            why.append(f"At {GRADE_LABEL[g]}: {sized['fails'][0]} Paper only.")
            g, sized = "C", sized_plan(c, s, "C")
        if sized["qty"] <= 0:
            c["plan"] = plan_summary(sized)
            c["rank"], c["grade"], c["rejectReason"] = None, None, sized["fails"][0]
            rejected.append(c)
            continue
        c["grade"], c["gradeNotes"], c["sizeLabel"] = g, why, GRADE_LABEL[g]
        c["plan"] = plan_summary(sized)
        if c.get("partial1R") is None:
            risk = c["entry"] - c["stop"]
            c["partial1R"] = round(c["entry"] + risk, 4)
        if c.get("exitVwap") is None and c.get("vwap24h") is not None:
            c["exitVwap"] = c["vwap24h"]
        c["exitPlan"] = exit_plan(c)
        c["management"] = " ".join(v for k, v in c["exitPlan"].items() if k != "chart" and v)
        if g != "A" and c.get("confidence") == "high":
            c["confidence"] = "medium"
        if g == "C":
            c["confidence"] = "low"
        passed.append(c)
    passed.sort(
        key=lambda c: (
            c["grade"],
            STATE_PRIORITY.get(c.get("epState"), 5),
            -(c.get("epScore") or 0),
            -(c.get("momentum") or 0),
            -(c.get("plan", {}).get("net_rr") or 0),
        )
    )
    for i, c in enumerate(passed):
        if i < MAX_RANKED:
            c["rank"], c["rejectReason"] = i + 1, None
        else:
            c["rank"], c["rejectReason"] = None, "Outside the top 3."
    ranked = [c for c in passed if c["rank"]]
    tradable = [c for c in ranked if c["grade"] in ("A", "B")]
    if not tradable and not no_trade_reason:
        if ranked:
            no_trade_reason = "No A or B setup: the picks below are paper-only (grade C)."
        else:
            reasons = [c["rejectReason"] for c in rejected[:3]]
            no_trade_reason = ("Nothing passed the hard filters. " + " ".join(reasons)).strip()
    # Before the open, names that only fail for lack of levels (every ASX name,
    # US names with no pre-market trades or fading below pre-market VWAP) are
    # still worth watching: list them with their watch plan, never ranked.
    watchlist = [
        {
            k: c.get(k)
            for k in (
                "symbol",
                "name",
                "market",
                "catalyst",
                "sourceUrl",
                "priceAtScan",
                "changePct",
                "epState",
                "watchPlan",
                "pmHigh",
                "pmVwap",
            )
            if c.get(k) is not None
        }
        for c in rejected
        if phase == "preopen"
        and c.get("watchPlan")
        and c.get("rejectReason") == (c.get("levelNote") or "No entry/stop/target levels.")
    ]
    if not tradable and watchlist and not ranked and phase == "preopen":
        no_trade_reason = "Pre-open: no confirmed setup yet. Watch the names below at the open."
    market = dict(market or {})
    if regime is not None:
        items = list(market.get("items") or [])
        items.append({"name": "Crypto regime", "value": f"{regime:.0f}/100", "change": zone or ""})
        market["items"] = items
    doc = {
        "scannedAt": scanned_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": session,
        "market": market,
        "fx": {"AUDUSD": s.audusd},
        "noTrade": not tradable,
        "noTradeReason": None if tradable else no_trade_reason,
        "candidates": ranked + [c for c in passed if not c["rank"]] + rejected,
        "phase": phase,
        "watchlist": watchlist,
        "notes": notes,
        "rules": {
            "maxStopPct": s.maxStopPct,
            "targetR": s.targetR,
            "riskPct": s.riskPct,
            "gradeRisk": GRADE_RISK,
        },
        "pipeline": {
            "skill": "momentum-desk-daytrade",
            "rulesVersion": 2,
            "epAnalyzer": bool(eps),
            "cryptoRegime": regime,
        },
    }
    validate(doc)
    return doc


def sized_plan(c: dict[str, Any], s: Settings, g: str) -> dict[str, Any]:
    return plan_trade(
        broker_key(c),
        c["entry"],
        c["stop"],
        c["target1"],
        s,
        symbol=c["symbol"],
        risk_mult=GRADE_RISK[g],
    ).to_dict()


def plan_summary(plan: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "verdict",
        "net_rr",
        "breakeven_win_rate",
        "stop_pct",
        "target_pct",
        "fees_round_trip",
        "currency",
        "qty",
        "value",
        "net_win",
        "net_loss",
    )
    return {k: plan[k] for k in keys if k in plan}


def validate(doc: dict[str, Any]) -> None:
    for key in ("scannedAt", "session", "market", "noTrade", "candidates"):
        if key not in doc:
            raise ValueError(f"scan document missing {key}")
    ranks = [c["rank"] for c in doc["candidates"] if c.get("rank")]
    if len(ranks) > MAX_RANKED or len(set(ranks)) != len(ranks):
        raise ValueError("ranks must be unique and at most 3")
    for c in doc["candidates"]:
        if c.get("rank") and None in (c.get("entry"), c.get("stop"), c.get("target1")):
            raise ValueError(f"ranked candidate {c['symbol']} lacks levels")
        if c.get("rank") and c.get("grade") not in ("A", "B", "C"):
            raise ValueError(f"ranked candidate {c['symbol']} lacks a grade")
        url = c.get("sourceUrl")
        if url and not str(url).startswith("https://"):
            raise ValueError(f"non-https source for {c['symbol']}")
    json.dumps(doc, allow_nan=False)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build a Momentum Desk scan document")
    p.add_argument("--session", required=True)
    p.add_argument("--market-json", required=True)
    p.add_argument("--candidates-json", required=True)
    p.add_argument("--ep-report", help="stockbee-episodic-pivot-analyzer JSON report")
    p.add_argument("--crypto-regime-json", help="crypto-regime-analyzer JSON report")
    p.add_argument("--levels-json", help="ibkr_features.py levels output")
    p.add_argument("--settings-json", help="Momentum Desk settings document")
    p.add_argument("--scanned-at")
    p.add_argument("--no-trade-reason")
    p.add_argument("--notes", default="")
    p.add_argument(
        "--phase",
        choices=["preopen", "open"],
        default="open",
        help="preopen: keep watch-only names in a watchlist",
    )
    p.add_argument("--output", required=True)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cands = load_json(args.candidates_json)
        if isinstance(cands, dict):
            cands = cands.get("candidates", [])
        doc = build(
            args.session,
            load_json(args.market_json) or {},
            cands,
            Settings.from_dict(load_json(args.settings_json)),
            ep_report=load_json(args.ep_report),
            regime_report=load_json(args.crypto_regime_json),
            scanned_at=args.scanned_at,
            no_trade_reason=args.no_trade_reason,
            notes=args.notes,
            levels=load_json(args.levels_json),
            phase=args.phase,
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    ranked = [f"{c['symbol']} ({c['grade']})" for c in doc["candidates"] if c.get("rank")]
    print(f"wrote {args.output}: {'ranked ' + ', '.join(ranked) if ranked else 'no trade'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
