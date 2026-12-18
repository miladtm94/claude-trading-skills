#!/usr/bin/env python3
"""Send a Momentum Desk scan to Telegram.

Reads the scan document written by build_scan.py and posts one message to a
Telegram chat through the Bot API. Grade A setups are flagged GOLDEN; any A or
B setup makes the message ring, while "no trade" and watch-only scans arrive
silently so they don't wake you.

Credentials never come from the repo. In order:

1. Environment variables ``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_CHAT_ID``
   (a cloud environment's variables, in Claude Code scheduled tasks)
2. ``--settings-file``: the ``settings/telegram`` document of the Momentum Desk
   database (``botToken``, ``chatId``), saved by ``db_get`` with ``as_file``
   so the token never appears in a transcript. Milad enters it in the app's
   Rules tab under "Telegram alerts".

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
import re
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
ORDER_WORD = {"buy-stop": "Buy above", "market": "Buy now near", "limit": "Limit buy at"}
MOOD = {"risk-on": "🟢", "mixed": "🟠", "risk-off": "🔴"}
MARKET_FLAG = {"US": "🇺🇸", "ASX": "🇦🇺", "Crypto": "🪙", "CRYPTO": "🪙"}
SEP = "──────────"


def esc(value: Any) -> str:
    return html.escape(str(value), quote=False)


def fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def short(text: Any, limit: int = 150) -> str:
    """Cut to ``limit`` characters, at a sentence end when one is near."""
    t = " ".join(str(text or "").split())
    if len(t) > limit:
        cut = t[:limit]
        stop = max(cut.rfind(". "), cut.rfind("; "))
        if stop > limit // 2:
            t = cut[: stop + 1] if cut[stop] == "." else cut[:stop] + "."
        else:
            t = cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return t


def first_sentence(text: Any, limit: int = 140) -> str:
    t = " ".join(str(text or "").split())
    m = re.search(r"[.!?](\s|$)", t)
    return short(t[: m.end()].strip() if m else t, limit)


def ticker(symbol: Any) -> str:
    """BTCUSD -> BTC for display; stocks unchanged."""
    s = str(symbol or "")
    return s[:-3] if s.endswith("USD") and len(s) > 3 else s


def item_label(i: dict[str, Any]) -> str:
    """'S&P 500 (close 17 Dec)' + '+3.19%' -> 'S&P 500 +3.19%'."""
    name = re.sub(r"\s*\([^)]*\)", "", str(i.get("name", ""))).strip()
    pct = re.compile(r"[+-]?\d[\d.,-]*%")
    val = ""
    for field in ("change", "value"):
        m = pct.search(str(i.get(field) or ""))
        if m:
            val = m.group(0)
            break
    if not val:
        raw = str(i.get("value") or i.get("change") or "")
        val = raw if len(raw) <= 14 else raw.split(" (")[0][:14]
    return f"{esc(name[:20])} {esc(val)}".strip()


def scan_time(doc: dict[str, Any]) -> str:
    raw = doc.get("scannedAt")
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return ""
    ts = t.astimezone(SYDNEY)
    syd = f"{ts:%a} {ts.day} {ts:%b %H:%M}"
    ny = t.astimezone(NEW_YORK).strftime("%H:%M")
    return f"🕐 {syd} Sydney · {ny} NY"


def money(plan: dict[str, Any]) -> str:
    qty, val, ccy = plan.get("qty"), plan.get("value"), plan.get("currency", "")
    if not qty:
        return ""
    q = f"{qty:g}" if isinstance(qty, float) else str(qty)
    v = f"{val:,.0f}" if isinstance(val, (int, float)) else fmt(val)
    return f"📦 Max {q} units ≈ {esc(ccy)} {v}"


def setup_lines(c: dict[str, Any]) -> list[str]:
    """A ranked A or B setup as a compact block."""
    g = c.get("grade")
    icon = "🟢" if g == "A" else "🟡"
    plan = c.get("plan") or {}
    flag = MARKET_FLAG.get(str(c.get("market")), "")
    size = esc(c.get("sizeLabel", ""))
    lines = [
        f"{icon} <b>{esc(ticker(c.get('symbol')))}</b> {flag} · grade {esc(g)} · {size}".rstrip(
            " ·"
        ),
        f"▶️ {ORDER_WORD.get(c.get('orderType'), 'Entry')} <b>{fmt(c.get('entry'))}</b>",
        f"🛑 Stop {fmt(c.get('stop'))}   🎯 {fmt(c.get('target1'))}  (½ at {fmt(c.get('partial1R'))})",
    ]
    extra = []
    if plan.get("net_rr") is not None:
        extra.append(f"⚖️ R:R {fmt(plan['net_rr'])}")
    if money(plan):
        extra.append(money(plan))
    if c.get("broker"):
        extra.append(f"🏦 {esc(c['broker'])}")
    if extra:
        lines.append("  ".join(extra))
    if c.get("catalyst"):
        lines.append(f"📰 {esc(short(c['catalyst']))}")
    if c.get("entryTrigger"):
        lines.append(f"⏱ {esc(short(c['entryTrigger'], 130))}")
    x = c.get("exitPlan") or {}
    if x:
        lines.append(f"📋 <b>Exit plan</b> · {esc(x.get('chart', ''))} chart")
        for icon, key in (
            ("🛑", "stop"),
            ("⚠️", "early"),
            ("✂️", "partial"),
            ("📈", "trail"),
            ("🎯", "target"),
            ("⏰", "time"),
        ):
            if x.get(key):
                lines.append(f"{icon} {esc(x[key])}")
    elif c.get("invalidIf"):
        lines.append(f"❌ {esc(short(c['invalidIf'], 160))}")
    if c.get("dataStatus") not in (None, "REALTIME"):
        lines.append("⚠️ Delayed prices: check live before entering")
    return lines


def paper_line(c: dict[str, Any]) -> str:
    return (
        f"⚪ {esc(ticker(c.get('symbol')))}: {ORDER_WORD.get(c.get('orderType'), 'entry').lower()} "
        f"{fmt(c.get('entry'))} · stop {fmt(c.get('stop'))} · 🎯 {fmt(c.get('target1'))}"
    )


def compose(doc: dict[str, Any]) -> tuple[str, bool]:
    """Return (HTML message, ring). Ring only when an A or B setup is ranked."""
    cands = doc.get("candidates", [])
    ranked = sorted((c for c in cands if c.get("rank")), key=lambda c: c["rank"])
    tradable = [c for c in ranked if c.get("grade") in ("A", "B")]
    paper = [c for c in ranked if c.get("grade") not in ("A", "B")]
    golden = any(c.get("grade") == "A" for c in tradable)
    session = esc(doc.get("session", ""))
    if golden:
        title = f"🟢 <b>GOLDEN TRADE · {session}</b>"
    elif tradable:
        title = f"🟡 <b>Setup · {session}</b>"
    else:
        title = f"💤 <b>No trade · {session}</b>"
    out = [title, scan_time(doc)]
    mkt = doc.get("market") or {}
    mood = str(mkt.get("mood") or "").lower()
    if mood or mkt.get("summary"):
        out.append(f"{MOOD.get(mood, '🌡')} {esc(short(mkt.get('summary') or mood, 160))}")
    items = [
        item_label(i) for i in (mkt.get("items") or [])[:5] if isinstance(i, dict) and i.get("name")
    ]
    if items:
        out.append("📊 " + " · ".join(items))
    for c in tradable:
        out += ["", SEP] + setup_lines(c)
    if not tradable:
        if doc.get("noTradeReason"):
            out += ["", f"🔎 {esc(first_sentence(doc['noTradeReason']))}"]
        movers = sorted(
            (
                c
                for c in cands
                if not c.get("rank") and isinstance(c.get("changePct"), (int, float))
            ),
            key=lambda c: -c["changePct"],
        )[:3]
        if movers:
            out.append(
                "📈 Closest: "
                + " · ".join(
                    f"{esc(ticker(c.get('symbol')))} {c['changePct']:+.1f}%" for c in movers
                )
            )
    if paper:
        out += ["", "📝 <b>Paper only</b>"] + [paper_line(c) for c in paper]
    watch = doc.get("watchlist") or []
    if watch:
        shown = watch[:5]
        plans = {w.get("watchPlan") for w in shown if w.get("watchPlan")}
        shared = len(plans) == 1 and len(shown) > 1
        out += ["", "👀 <b>Watch at the open</b>"]
        if shared:
            out.append(f"↳ {esc(short(next(iter(plans)), 170))}")
        for w in shown:
            move = (
                f" {w['changePct']:+.1f}%" if isinstance(w.get("changePct"), (int, float)) else ""
            )
            out.append(
                f"• <b>{esc(ticker(w.get('symbol')))}</b>{move} · {esc(short(w.get('catalyst'), 90))}"
            )
            if w.get("watchPlan") and not shared:
                out.append(f"   ↳ {esc(short(w['watchPlan'], 120))}")
    text = "\n".join(line for line in out if line is not None)
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 20].rsplit("\n", 1)[0] + "\n…"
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


def read_settings_file(path: str) -> tuple[str, str]:
    """botToken and chatId from a db_get file (JSON lines, possibly wrapped)."""

    def find(obj: Any) -> tuple[str, str] | None:
        if isinstance(obj, dict):
            if obj.get("botToken") and obj.get("chatId"):
                return str(obj["botToken"]).strip(), str(obj["chatId"]).strip()
            for v in obj.values():
                hit = find(v)
                if hit:
                    return hit
        elif isinstance(obj, list):
            for v in obj:
                hit = find(v)
                if hit:
                    return hit
        return None

    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return "", ""
    for line in [text, *text.splitlines()]:
        start = line.find("{")
        if start < 0:
            continue
        try:
            hit = find(json.loads(line[start:]))
        except ValueError:
            continue
        if hit:
            return hit
    return "", ""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Send a Momentum Desk scan to Telegram")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--scan-json", help="scan document from build_scan.py")
    src.add_argument("--text", help="send this plain text instead of a scan")
    src.add_argument("--test", action="store_true", help="send a short test message")
    p.add_argument("--silent", action="store_true", help="deliver without sound")
    p.add_argument("--dry-run", action="store_true", help="print the message, don't send")
    p.add_argument(
        "--settings-file", help="db_get file of settings/telegram (used when env vars are unset)"
    )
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
    if (not token or not chat_id) and args.settings_file:
        token, chat_id = read_settings_file(args.settings_file)
    if not token or not chat_id:
        print(
            "telegram: not configured (no TELEGRAM_* variables and no saved Telegram details "
            "in Momentum Desk settings); skipped"
        )
        return 0
    ok, why = send(token, chat_id, text, silent)
    print(f"telegram: {'sent' if ok else 'FAILED - ' + why}{' (silent)' if ok and silent else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
