#!/usr/bin/env python3
"""Turn Momentum Desk scan documents into local log files.

The scheduled log-sync task lists the ``scans`` (and ``outcomes``) collections
of the Momentum Desk database to a JSON-lines file and runs this script. It
writes, under ``--out-dir`` (normally ``logs/momentum-desk``, which git ignores):

- ``<YYYY-MM>/<scan id>.json``: the full scan document
- ``<YYYY-MM>/<YYYY-MM-DD>.md``: a readable digest of that day's scans and
  replay outcomes, newest scan first

Only scans whose ``scannedAt`` falls within ``--days`` of now are written, so a
run touches a small, fixed set of files. Prints a JSON manifest of the files
written (relative paths) for the task to copy to the computer.

Example:
  python3 export_logs.py --scans-jsonl work/scans.jsonl --outcomes-jsonl work/outcomes.jsonl \
      --out-dir out/momentum-desk --days 3
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo("Australia/Sydney")


def read_jsonl(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        start = line.find("{")
        if start < 0:
            continue
        try:
            row = json.loads(line[start:])
        except ValueError:
            continue
        if isinstance(row, dict) and "id" in row and isinstance(row.get("data"), dict):
            rows.append(row)
    return rows


def when(doc: dict[str, Any]) -> datetime | None:
    raw = doc.get("scannedAt") or doc.get("replayedAt") or doc.get("updatedAt")
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def scan_lines(doc_id: str, d: dict[str, Any]) -> list[str]:
    t = when(d)
    stamp = t.astimezone(SYDNEY).strftime("%H:%M") if t else "?"
    head = f"## {stamp} Sydney · {d.get('session', doc_id)}"
    out = [head, ""]
    mkt = d.get("market") or {}
    if mkt.get("mood") or mkt.get("summary"):
        out.append(f"Market: {mkt.get('mood', '')}. {mkt.get('summary', '')}".strip())
    ranked = sorted((c for c in d.get("candidates", []) if c.get("rank")), key=lambda c: c["rank"])
    if d.get("noTrade"):
        out.append(f"No trade: {d.get('noTradeReason') or ''}".strip())
    for c in ranked:
        plan = c.get("plan") or {}
        out.append(
            f"- {c.get('rank')}. **{c.get('symbol')}** ({c.get('market')}) grade {c.get('grade')} · "
            f"{c.get('orderType', '')} {c.get('entry')} · stop {c.get('stop')} · "
            f"target {c.get('target1')} · net R:R {plan.get('net_rr')} · {c.get('catalyst', '')}"
        )
    for w in d.get("watchlist") or []:
        out.append(f"- watch **{w.get('symbol')}**: {w.get('watchPlan', '')}")
    rejected = [c for c in d.get("candidates", []) if not c.get("rank") and c.get("rejectReason")]
    if rejected:
        out.append(
            "- rejected: "
            + "; ".join(f"{c.get('symbol')} ({c.get('rejectReason')})" for c in rejected[:8])
        )
    if d.get("notes"):
        out.append(f"\nNotes: {d['notes']}")
    out.append(f"\n`{doc_id}`\n")
    return out


def outcome_lines(doc_id: str, d: dict[str, Any]) -> list[str]:
    rows = d.get("results") or d.get("candidates") or []
    parts = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        result = r.get("result") or r.get("outcome") or ""
        if result in ("NO_DATA", ""):
            continue  # names that were never ranked or had no bars
        rr = f" {r['r']:+.2f}R" if isinstance(r.get("r"), (int, float)) else ""
        parts.append(f"{r.get('symbol')} {result}{rr}")
    return [f"- replay `{doc_id}`: " + ("; ".join(parts) if parts else "see JSON")]


def export(
    scans: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    out_dir: Path,
    days: int,
    now: datetime,
) -> list[str]:
    cutoff = now - timedelta(days=days)
    written: list[str] = []
    by_day: dict[str, list[tuple[datetime, str, dict[str, Any]]]] = defaultdict(list)
    for row in scans:
        d = row["data"]
        t = when(d)
        if t is None or t < cutoff:
            continue
        day = t.astimezone(SYDNEY).date().isoformat()
        month_dir = out_dir / day[:7]
        month_dir.mkdir(parents=True, exist_ok=True)
        name = row["id"].replace("/", "_") + ".json"
        (month_dir / name).write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        written.append(f"{day[:7]}/{name}")
        by_day[day].append((t, row["id"], d))
    out_by_day: dict[str, list[str]] = defaultdict(list)
    for row in outcomes:
        t = when(row["data"]) or when({"updatedAt": row.get("updatedAt")})
        if t is None or t < cutoff:
            continue
        out_by_day[t.astimezone(SYDNEY).date().isoformat()] += outcome_lines(row["id"], row["data"])
    for day in sorted(set(by_day) | set(out_by_day)):
        lines = [f"# Momentum Desk log · {day} (Sydney)", ""]
        for _, doc_id, d in sorted(by_day.get(day, []), key=lambda x: x[0], reverse=True):
            lines += scan_lines(doc_id, d)
        if out_by_day.get(day):
            lines += ["## Replays", ""] + out_by_day[day] + [""]
        path = out_dir / day[:7] / f"{day}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        written.append(f"{day[:7]}/{day}.md")
    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export Momentum Desk scans to log files")
    p.add_argument("--scans-jsonl", required=True)
    p.add_argument("--outcomes-jsonl")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--now", help="ISO time (default: now)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    now = (
        datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        if args.now
        else datetime.now(timezone.utc)
    )
    try:
        scans = read_jsonl(args.scans_jsonl)
        outcomes = read_jsonl(args.outcomes_jsonl)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    files = export(scans, outcomes, Path(args.out_dir), args.days, now)
    print(json.dumps({"written": files}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
