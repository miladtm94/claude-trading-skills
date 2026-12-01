#!/usr/bin/env python3
"""Size an intraday momentum trade for an Australian trader and return GO / CAUTION / SKIP.

Examples:
  python3 plan_trade.py --broker betashares --symbol BHP --entry 45.20 --stop 44.95 --target 45.66
  python3 plan_trade.py --broker kraken --symbol BTC/AUD --entry 100000 --stop 99600 \
      --target 101000 --kraken-tier t1
  python3 plan_trade.py --batch-json candidates.json --settings-json settings.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from md_core import BROKERS, KRAKEN_TIERS, Settings, plan_trade  # noqa: E402


def load_json(path: str | None):
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def build_settings(args: argparse.Namespace) -> Settings:
    s = Settings.from_dict(load_json(args.settings_json))
    overrides = {
        "account": args.account,
        "riskPct": args.risk_pct,
        "krakenTier": args.kraken_tier,
        "ibkrPlan": args.ibkr_plan,
        "audusd": args.audusd,
        "slipPct": args.slip_pct,
    }
    return Settings.from_dict(
        {**s.__dict__, **{k: v for k, v in overrides.items() if v is not None}}
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--broker", choices=BROKERS)
    p.add_argument("--symbol", default="")
    p.add_argument("--entry", type=float)
    p.add_argument("--stop", type=float)
    p.add_argument("--target", type=float)
    p.add_argument("--entry-kind", choices=("maker", "taker"), default="maker")
    p.add_argument("--batch-json", help="JSON list of {broker, symbol, entry, stop, target}")
    p.add_argument("--settings-json", help="Momentum Desk settings document (JSON)")
    p.add_argument("--account", type=float, help="Account size in AUD")
    p.add_argument("--risk-pct", type=float)
    p.add_argument("--kraken-tier", choices=sorted(KRAKEN_TIERS))
    p.add_argument("--ibkr-plan", choices=("fixed", "tiered"))
    p.add_argument("--audusd", type=float)
    p.add_argument("--slip-pct", type=float)
    p.add_argument("--output", help="Write JSON here instead of stdout")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        s = build_settings(args)
        if args.batch_json:
            rows = load_json(args.batch_json)
            if isinstance(rows, dict):
                rows = rows.get("candidates", [])
            result = [
                plan_trade(
                    r["broker"],
                    float(r["entry"]),
                    float(r["stop"]),
                    float(r.get("target", r.get("target1"))),
                    s,
                    symbol=r.get("symbol", ""),
                    entry_kind=r.get("entryKind", "maker"),
                ).to_dict()
                for r in rows
            ]
        else:
            if None in (args.broker, args.entry, args.stop, args.target):
                print(
                    "error: --broker, --entry, --stop and --target are required "
                    "(or use --batch-json)",
                    file=sys.stderr,
                )
                return 1
            result = plan_trade(
                args.broker,
                args.entry,
                args.stop,
                args.target,
                s,
                symbol=args.symbol,
                entry_kind=args.entry_kind,
            ).to_dict()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
