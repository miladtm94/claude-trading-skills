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

from md_core import RANKABLE_EP_STATES, STATE_PRIORITY, Settings, plan_trade  # noqa: E402

MARKETS = {"ASX": "ASX", "US": "US", "CRYPTO": "Crypto"}
DEFAULT_BROKER = {"ASX": "Betashares", "US": "IBKR", "Crypto": "Kraken"}
EP_STATE_REASON = {
    "DELAYED_EP_WATCH": "EP analyzer: DELAYED_EP_WATCH - do not chase Day 1; watch for a pullback.",
    "CATALYST_WATCH": "EP analyzer: CATALYST_WATCH - price/volume has not confirmed the news.",
    "REJECT": "EP analyzer: REJECT - catalyst or price action too weak.",
}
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
    c.setdefault("timeStopMin", 60)
    url = c.get("sourceUrl")
    if url is not None and not (isinstance(url, str) and url.startswith("https://")):
        c["sourceUrl"] = None
    for key in ("priceAtScan", "changePct", "relVol", "momentum", "entry", "stop", "target1"):
        if key in c:
            c[key] = num(c[key])
    if c.get("target1") is None and num(c.get("target")) is not None:
        c["target1"] = num(c.get("target"))
    c.pop("target", None)
    return c


def first_rejection(
    c: dict[str, Any],
    ep: dict[str, Any] | None,
    regime: float | None,
    s: Settings,
    ep_required: bool = False,
) -> tuple[str | None, dict[str, Any] | None]:
    if c.get("rejectReason"):
        return c["rejectReason"], None
    change, price = c.get("changePct"), c.get("priceAtScan")
    if change is not None and change > 20:
        return f"Up {change:.0f}% already: chasing risk (max 20%).", None
    if price is not None and (
        (c["market"] == "US" and price < 5) or (c["market"] == "ASX" and price < 0.5)
    ):
        return "Penny stock: below the minimum price.", None
    if c["market"] != "Crypto" and ep is None and ep_required:
        return "Not scored by the EP analyzer.", None
    if c["market"] != "Crypto" and ep is not None and ep.get("state") not in RANKABLE_EP_STATES:
        return EP_STATE_REASON.get(ep.get("state"), f"EP analyzer state {ep.get('state')}."), None
    if c["market"] == "Crypto" and regime is not None and regime < CRYPTO_MIN_REGIME:
        return f"Crypto regime risk-off (score {regime:.0f}/100).", None
    if c.get("momentum") is not None and c["momentum"] < 4:
        return f"Momentum {c['momentum']:.0f}/5 is below 4.", None
    if None in (c.get("entry"), c.get("stop"), c.get("target1")):
        return "No entry/stop/target levels.", None
    plan = plan_trade(broker_key(c), c["entry"], c["stop"], c["target1"], s, symbol=c["symbol"])
    if plan.verdict == "SKIP":
        return plan.fails[0], plan.to_dict()
    return None, plan.to_dict()


LEVEL_FIELDS = ("entry", "stop", "target1", "entryTrigger", "invalidIf", "setup")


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
) -> dict[str, Any]:
    candidates = merge_levels(candidates, levels)
    eps = ep_index(ep_report)
    regime, zone = crypto_regime(regime_report)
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
        reason, plan = first_rejection(c, ep, regime, s, ep_required=bool(eps))
        if plan:
            c["plan"] = {
                k: plan[k]
                for k in (
                    "verdict",
                    "net_rr",
                    "breakeven_win_rate",
                    "stop_pct",
                    "fees_round_trip",
                    "currency",
                )
            }
        if reason:
            c["rank"], c["rejectReason"] = None, reason
            rejected.append(c)
        else:
            if c.get("confidence") == "high" and (
                c.get("epState") == "DAY1_WATCH" or c.get("dataStatus") not in (None, "REALTIME")
            ):
                c["confidence"] = "medium"
            passed.append(c)
    passed.sort(
        key=lambda c: (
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
    if not ranked and not no_trade_reason:
        reasons = [c["rejectReason"] for c in rejected[:3]]
        no_trade_reason = ("Nothing passed the filters. " + " ".join(reasons)).strip()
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
        "noTrade": not ranked,
        "noTradeReason": None if ranked else no_trade_reason,
        "candidates": ranked + [c for c in passed if not c["rank"]] + rejected,
        "notes": notes,
        "pipeline": {
            "skill": "momentum-desk-daytrade",
            "epAnalyzer": bool(eps),
            "cryptoRegime": regime,
        },
    }
    validate(doc)
    return doc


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
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    ranked = [c["symbol"] for c in doc["candidates"] if c.get("rank")]
    print(f"wrote {args.output}: {'ranked ' + ', '.join(ranked) if ranked else 'no trade'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
