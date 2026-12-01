#!/usr/bin/env python3
"""Review a Momentum Desk trade journal: performance, circuit breaker and lessons.

Reads the journal documents exported from the Momentum Desk app (a JSON list,
or {"docs": [...]}) plus the settings document. Computes P&L net of fees in
AUD, win rate, expectancy, plan adherence and breakdowns, evaluates the same
circuit-breaker rules as drawdown-circuit-breaker (daily, losing streak,
weekly, monthly) adapted to Sydney time and intraday trading, and writes a
review document for the app's ``reviews/<date>`` path plus a markdown report.

Optionally exports closed trades as trader-memory-core manual-ingest records
so the repo's postmortem tools can be run on the same history.

Example:
  python3 review_journal.py --journal-json work/journal.json \
      --settings-json work/settings.json --output-dir reports/
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from md_core import Settings  # noqa: E402

TZ = ZoneInfo("Australia/Sydney")
BROKER_LABEL = {
    "betashares": "Betashares",
    "ibkr-asx": "IBKR ASX",
    "ibkr-us": "IBKR US",
    "kraken": "Kraken",
}


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fnum(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def pnl_aud(t: dict[str, Any]) -> float | None:
    entry, exit_, qty = fnum(t.get("entry")), fnum(t.get("exit")), fnum(t.get("qty"))
    if None in (entry, exit_, qty):
        return None
    fees = fnum(t.get("fees"))
    if fees is None:
        fees = fnum(t.get("estFees")) or 0.0
    fx = fnum(t.get("fx")) or 1.0
    return ((exit_ - entry) * qty - fees) / fx


def closed_trades(journal: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for t in journal:
        p = pnl_aud(t)
        ts = parse_ts(t.get("closedAt")) or parse_ts(t.get("createdAt"))
        if p is None or ts is None:
            continue
        row = dict(t)
        row["_pnl"], row["_closed"] = p, ts
        row["_opened"] = parse_ts(t.get("createdAt")) or ts
        out.append(row)
    out.sort(key=lambda r: r["_closed"])
    return out


def stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [r["_pnl"] for r in rows]
    wins = [p for p in pnls if p >= 0]
    losses = [p for p in pnls if p < 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    followed = [r for r in rows if r.get("followed") is True]
    broken = [r for r in rows if r.get("followed") is False]
    return {
        "trades": len(rows),
        "winRate": round(len(wins) / len(rows) * 100, 1) if rows else None,
        "net": round(sum(pnls), 2),
        "avgWin": round(gross_win / len(wins), 2) if wins else None,
        "avgLoss": round(-gross_loss / len(losses), 2) if losses else None,
        "expectancy": round(sum(pnls) / len(rows), 2) if rows else None,
        "profitFactor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "planFollowedPct": round(len(followed) / len(rows) * 100, 1) if rows else None,
        "netWhenFollowed": round(sum(r["_pnl"] for r in followed), 2),
        "netWhenBroken": round(sum(r["_pnl"] for r in broken), 2),
    }


def breakdown(rows: list[dict[str, Any]], key) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    out = []
    for name, grp in sorted(groups.items()):
        s = stats(grp)
        out.append(
            {
                "name": name,
                "trades": s["trades"],
                "winRate": s["winRate"],
                "net": s["net"],
                "expectancy": s["expectancy"],
            }
        )
    return out


def circuit_breaker(rows: list[dict[str, Any]], s: Settings, now: datetime) -> dict[str, Any]:
    local = now.astimezone(TZ)
    day0 = local.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = day0 - timedelta(days=day0.weekday())
    month0 = day0.replace(day=1)
    done = [r for r in rows if r["_closed"] <= now]
    today = [r for r in done if r["_closed"].astimezone(TZ) >= day0]
    net_today = sum(r["_pnl"] for r in today)
    net_week = sum(r["_pnl"] for r in done if r["_closed"].astimezone(TZ) >= week0)
    net_month = sum(r["_pnl"] for r in done if r["_closed"].astimezone(TZ) >= month0)
    losses_today = sum(1 for r in today if r["_pnl"] < 0)
    reasons: list[str] = []
    state, until = "TRADING_ALLOWED", None

    rank = {"TRADING_ALLOWED": 0, "COOLDOWN": 1, "HALTED": 2}

    def escalate(new_state: str, why: str, until_dt: datetime) -> None:
        nonlocal state, until
        reasons.append(why)
        if rank[new_state] > rank[state]:
            state, until = new_state, until_dt
        elif rank[new_state] == rank[state] and (until is None or until_dt > until):
            until = until_dt

    acct = s.account
    if net_today <= -acct * s.dailyLossPct / 100:
        escalate(
            "HALTED",
            f"Daily loss {net_today:.2f} reached {s.dailyLossPct}% limit.",
            day0 + timedelta(days=1),
        )
    if losses_today >= s.maxLosses:
        escalate(
            "HALTED",
            f"{losses_today} losses today (limit {s.maxLosses}).",
            day0 + timedelta(days=1),
        )
    if net_week <= -acct * s.weeklyLossPct / 100:
        escalate(
            "HALTED",
            f"Week-to-date loss {net_week:.2f} reached {s.weeklyLossPct}% limit.",
            week0 + timedelta(days=7),
        )
    if net_month <= -acct * s.monthlyLossPct / 100:
        nxt = (month0 + timedelta(days=32)).replace(day=1)
        escalate(
            "HALTED", f"Month-to-date loss {net_month:.2f} reached {s.monthlyLossPct}% limit.", nxt
        )
    streak = done[-s.maxLosses :] if s.maxLosses > 0 else []
    if len(streak) == s.maxLosses and all(r["_pnl"] < 0 for r in streak):
        end = streak[-1]["_closed"] + timedelta(hours=24)
        if end > now:
            escalate("COOLDOWN", f"{s.maxLosses} losing trades in a row: 24-hour cooldown.", end)
    if done and done[-1]["_pnl"] < 0:
        end = done[-1]["_closed"] + timedelta(minutes=s.revengeMinutes)
        if end > now:
            escalate(
                "COOLDOWN",
                f"Revenge-trade window: last trade lost; wait {s.revengeMinutes} minutes.",
                end,
            )
    return {
        "state": state,
        "reasons": reasons,
        "until": until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if until else None,
        "netToday": round(net_today, 2),
        "netWeek": round(net_week, 2),
        "netMonth": round(net_month, 2),
        "lossesToday": losses_today,
    }


def insights(
    all_s: dict[str, Any], rows: list[dict[str, Any]], by_broker: list[dict[str, Any]]
) -> list[str]:
    out: list[str] = []
    n = all_s["trades"]
    if n < 30:
        out.append(f"{n} of 30 closed trades: too few to judge the edge yet; keep size small.")
    if n and all_s["expectancy"] is not None and all_s["expectancy"] < 0:
        out.append(
            f"Average result is {all_s['expectancy']:.2f} AUD per trade after fees: "
            "no edge yet. Cut size or pause and review entries."
        )
    if all_s["netWhenBroken"] < 0 and any(r.get("followed") is False for r in rows):
        out.append(
            f"Trades where the plan was broken lost {all_s['netWhenBroken']:.2f} AUD in total."
        )
    for b in by_broker:
        if b["trades"] >= 3 and b["net"] < 0:
            out.append(
                f"{b['name']} is net negative ({b['net']:.2f} AUD over {b['trades']} "
                "trades); check fees and spread for that venue."
            )
    late = [
        r
        for r in rows
        if r["_opened"].astimezone(TZ).hour >= 15 and r.get("broker") in ("betashares", "ibkr-asx")
    ]
    if len(late) >= 3 and sum(r["_pnl"] for r in late) < 0:
        out.append("ASX entries after 3pm are net negative: avoid the last hour.")
    return out


def review(journal: list[dict[str, Any]], s: Settings, now: datetime) -> dict[str, Any]:
    rows = closed_trades(journal)
    week_rows = [r for r in rows if r["_closed"] >= now - timedelta(days=7)]
    all_s = stats(rows)
    by_broker = breakdown(rows, lambda r: BROKER_LABEL.get(r.get("broker"), str(r.get("broker"))))
    return {
        "generatedAt": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall": all_s,
        "last7Days": stats(week_rows),
        "byBroker": by_broker,
        "byHour": breakdown(rows, lambda r: f"{r['_opened'].astimezone(TZ).hour:02d}:00"),
        "breaker": circuit_breaker(rows, s, now),
        "openTrades": sum(1 for t in journal if t.get("exit") is None),
        "insights": insights(all_s, rows, by_broker),
        "currency": "AUD",
    }


def manual_records(journal: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """trader-memory-core ``--source manual`` ingest records for closed trades."""
    out = []
    for r in closed_trades(journal):
        out.append(
            {
                "ticker": str(r.get("symbol", "")).replace("/", "-"),
                "thesis_type": "pivot_breakout",
                "setup_type": "intraday_news_momentum",
                "thesis_statement": f"Intraday news-momentum trade via {r.get('broker')}",
                "entry_price": fnum(r.get("entry")),
                "entry_date": r["_opened"].astimezone(TZ).date().isoformat(),
                "shares": fnum(r.get("qty")),
                "stop_loss": fnum(r.get("stop")),
                "target_price": fnum(r.get("target")),
                "notes": (
                    f"exit {r.get('exit')} on {r['_closed'].astimezone(TZ).date()}; "
                    f"net {r['_pnl']:.2f} AUD after fees; plan followed: {r.get('followed')}"
                ),
            }
        )
    return out


def markdown(rev: dict[str, Any]) -> str:
    a, w, b = rev["overall"], rev["last7Days"], rev["breaker"]

    def fmt(v: Any, suffix: str = "") -> str:
        return "n/a" if v is None else f"{v}{suffix}"

    lines = [
        f"# Momentum Desk journal review ({rev['generatedAt']})",
        "",
        f"**Circuit breaker:** {b['state']}" + (f" until {b['until']}" if b["until"] else ""),
        "",
        *[f"- {r}" for r in b["reasons"]],
        "",
        "| Period | Trades | Win rate | Net AUD | Per trade | Plan followed |",
        "|---|---:|---:|---:|---:|---:|",
        f"| All time | {a['trades']} | {fmt(a['winRate'], '%')} | {a['net']} | "
        f"{fmt(a['expectancy'])} | {fmt(a['planFollowedPct'], '%')} |",
        f"| Last 7 days | {w['trades']} | {fmt(w['winRate'], '%')} | {w['net']} | "
        f"{fmt(w['expectancy'])} | {fmt(w['planFollowedPct'], '%')} |",
        "",
        "## By broker",
        "",
        "| Broker | Trades | Win rate | Net AUD |",
        "|---|---:|---:|---:|",
        *[
            f"| {x['name']} | {x['trades']} | {fmt(x['winRate'], '%')} | {x['net']} |"
            for x in rev["byBroker"]
        ],
        "",
        "## Insights",
        "",
        *[f"- {i}" for i in rev["insights"]],
        "",
    ]
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Review a Momentum Desk trade journal")
    p.add_argument("--journal-json", required=True)
    p.add_argument("--settings-json")
    p.add_argument("--as-of", help="ISO timestamp; default now")
    p.add_argument("--output-dir", default="reports")
    p.add_argument("--export-theses", help="Write trader-memory-core manual records here")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        with open(args.journal_json, encoding="utf-8") as fh:
            journal = json.load(fh)
        if isinstance(journal, dict):
            journal = journal.get("docs") or journal.get("journal") or []
        settings = {}
        if args.settings_json:
            with open(args.settings_json, encoding="utf-8") as fh:
                settings = json.load(fh)
        now = parse_ts(args.as_of) if args.as_of else datetime.now(timezone.utc)
        if now is None:
            raise ValueError(f"bad --as-of: {args.as_of}")
        rev = review(journal, Settings.from_dict(settings), now)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = now.astimezone(TZ).strftime("%Y-%m-%d")
    (out / f"momentum_desk_review_{stamp}.json").write_text(
        json.dumps(rev, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / f"momentum_desk_review_{stamp}.md").write_text(markdown(rev), encoding="utf-8")
    if args.export_theses:
        Path(args.export_theses).write_text(
            json.dumps(manual_records(journal), indent=2) + "\n", encoding="utf-8"
        )
    print(f"wrote {out}/momentum_desk_review_{stamp}.json; breaker {rev['breaker']['state']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
