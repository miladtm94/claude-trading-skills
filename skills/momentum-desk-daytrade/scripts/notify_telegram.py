#!/usr/bin/env python3
"""Send a Momentum Desk scan to Telegram.

Reads the scan document written by build_scan.py and posts one message to a
Telegram chat through the Bot API. Grade A setups are flagged GOLDEN; any A or
B setup makes the message ring, while "no trade" and watch-only scans arrive
silently so they don't wake you.

Credentials come from environment variables only (never from the repo):

- ``TELEGRAM_BOT_TOKEN``: the token @BotFather gave you
- ``TELEGRAM_CHAT_ID``: your chat id with the bot (a number)

When either is missing the script prints a note and exits 0, so a scan never
fails because Telegram is not set up. It never prints the token.

Examples:
  python3 notify_telegram.py --scan-json work/scan.json
  python3 notify_telegram.py --scan-json work/scan.json --dry-run
  python3 notify_telegram.py --test
  python3 notify_telegram.py --text "Market closed today (ASX holiday)." --silent
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

API = "https://api.telegram.org/bot{token}/sendMessage"
MAX_LEN = 4000  # Telegram's limit is 4096 characters
SYDNEY = ZoneInfo("Australia/Sydney")
NEW_YORK = ZoneInfo("America/New_York")
ORDER_WORD = {"buy-stop": "buy above", "market": "buy now near", "limit": "limit buy at"}


def esc(value: Any) -> str:
    return html.escape(str(value), quote=False)


def fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def scan_time(doc: dict[str, Any]) -> str:
    raw = doc.get("scannedAt")
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return ""
    ts = t.astimezone(SYDNEY)
    syd = f"{ts:%a} {ts.day} {ts:%b %H:%M}"
    ny = t.astimezone(NEW_YORK).strftime("%H:%M")
    return f"{syd} Sydney · {ny} New York"


def setup_lines(c: dict[str, Any]) -> list[str]:
    g = c.get("grade")
    tag = "🟢 GOLDEN" if g == "A" else ("🟡 SETUP" if g == "B" else "⚪ PAPER")
    plan = c.get("plan") or {}
    order = ORDER_WORD.get(c.get("orderType"), "entry")
    head = (
        f"{tag} {c.get('rank')} · <b>{esc(c.get('symbol'))}</b> ({esc(c.get('market'))}) · "
        f"grade {esc(g)} {esc(c.get('sizeLabel', ''))}"
    )
    levels = (
        f"{order} <b>{fmt(c.get('entry'))}</b> · stop {fmt(c.get('stop'))} · "
        f"half at {fmt(c.get('partial1R'))} · target {fmt(c.get('target1'))}"
    )
    if plan.get("net_rr") is not None:
        levels += f" · net R:R {fmt(plan['net_rr'])}"
    lines = [head, levels]
    if plan.get("qty"):
        lines.append(
            f"Size {fmt(plan['qty'])} ({esc(plan.get('currency', ''))} {fmt(plan.get('value'))}) "
            f"· broker {esc(c.get('broker', ''))}"
        )
    if c.get("catalyst"):
        lines.append(f"News: {esc(c['catalyst'])}")
    if c.get("entryTrigger"):
        lines.append(f"When: {esc(c['entryTrigger'])}")
    if c.get("invalidIf"):
        lines.append(f"Cancel if: {esc(c['invalidIf'])}")
    status = c.get("dataStatus")
    if status and status != "REALTIME":
        lines.append("⚠️ Prices delayed: recheck live before entering.")
    return lines


def compose(doc: dict[str, Any]) -> tuple[str, bool]:
    """Return (HTML message, ring). Ring only when an A or B setup is ranked."""
    ranked = sorted(
        (c for c in doc.get("candidates", []) if c.get("rank")), key=lambda c: c["rank"]
    )
    tradable = [c for c in ranked if c.get("grade") in ("A", "B")]
    golden = any(c.get("grade") == "A" for c in ranked)
    title = "🟢 GOLDEN TRADE" if golden else ("🟡 Setup" if tradable else "No trade")
    out = [f"<b>{title} · Momentum Desk · {esc(doc.get('session', ''))}</b>", scan_time(doc)]
    mkt = doc.get("market") or {}
    if mkt.get("mood") or mkt.get("summary"):
        out.append(f"Market: {esc(mkt.get('mood', ''))}. {esc(mkt.get('summary', ''))}".strip())
    items = [
        f"{esc(i.get('name'))} {esc(i.get('value'))} {esc(i.get('change', ''))}".strip()
        for i in (mkt.get("items") or [])[:6]
        if isinstance(i, dict)
    ]
    if items:
        out.append(" · ".join(items))
    if doc.get("noTrade") and doc.get("noTradeReason"):
        out.append(f"<i>{esc(doc['noTradeReason'])}</i>")
    for c in ranked:
        out.append("")
        out.extend(setup_lines(c))
    watch = doc.get("watchlist") or []
    if watch:
        out.append("")
        out.append("<b>👀 Watchlist for the open</b>")
        for w in watch[:6]:
            move = f" {fmt(w['changePct'])}%" if w.get("changePct") is not None else ""
            out.append(
                f"• <b>{esc(w.get('symbol'))}</b> ({esc(w.get('market'))}){move}: "
                f"{esc(w.get('catalyst', ''))}"
            )
            if w.get("watchPlan"):
                out.append(f"  {esc(w['watchPlan'])}")
    out.append("")
    out.append("Open Momentum Desk → Plan before entering. Research only; you place every order.")
    text = "\n".join(line for line in out if line is not None)
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 20].rsplit("\n", 1)[0] + "\n… (truncated)"
    return text, bool(tradable)


def send(token: str, chat_id: str, text: str, silent: bool, retries: int = 2) -> tuple[bool, str]:
    body = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
            "disable_notification": "true" if silent else "false",
        }
    ).encode()
    req = urllib.request.Request(API.format(token=token), data=body, method="POST")
    last = ""
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            if data.get("ok"):
                return True, "sent"
            last = str(data.get("description", "Telegram refused the message"))
        except urllib.error.HTTPError as exc:
            try:
                last = json.loads(exc.read().decode()).get("description", str(exc.code))
            except (ValueError, OSError):
                last = f"HTTP {exc.code}"
            if exc.code in (400, 401, 403, 404):
                break  # bad token, chat id or text: retrying will not help
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = f"network: {getattr(exc, 'reason', exc)}"
        time.sleep(2 * (attempt + 1))
    return False, last


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Send a Momentum Desk scan to Telegram")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--scan-json", help="scan document from build_scan.py")
    src.add_argument("--text", help="send this plain text instead of a scan")
    src.add_argument("--test", action="store_true", help="send a short test message")
    p.add_argument("--silent", action="store_true", help="deliver without sound")
    p.add_argument("--dry-run", action="store_true", help="print the message, don't send")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.scan_json:
        with open(args.scan_json, encoding="utf-8") as fh:
            text, ring = compose(json.load(fh))
    elif args.test:
        text, ring = "✅ Momentum Desk is connected to this chat.", True
    else:
        text, ring = esc(args.text), not args.silent
    silent = args.silent or not ring
    if args.dry_run:
        print(text)
        print(f"[dry run: {'silent' if silent else 'ring'}]")
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("telegram: not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing); skipped")
        return 0
    ok, why = send(token, chat_id, text, silent)
    print(f"telegram: {'sent' if ok else 'FAILED - ' + why}{' (silent)' if ok and silent else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
