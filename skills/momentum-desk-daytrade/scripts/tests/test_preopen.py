"""Pre-open scans: US pre-market levels, ASX watch plans, calendar and Telegram text."""

import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from build_scan import build as build_scan
from ibkr_features import build, extended_levels, parse_bars, resolve_phase
from market_calendar import status
from md_core import Settings
from notify_telegram import compose

SCRIPTS = Path(__file__).resolve().parents[1]
# Thu 17 Dec 2026, 8:45am New York (EST = UTC-5) = 13:45 UTC; open 9:30 = 14:30 UTC
NOW_PRE = datetime(2026, 12, 17, 13, 45, tzinfo=timezone.utc)
US_OPEN = datetime(2026, 12, 17, 14, 30, tzinfo=timezone.utc)

SNAP_US = {
    "1234@SMART": {
        "last": {"price": 24.80},
        "prior-close": {"priorClose": 22.00},
        "top-status": {"status": "REALTIME"},
    }
}


def bars(rows, base):
    """rows: (minutes from base, o, h, l, c, v)."""
    return {
        "time": [(base + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ") for m, *_ in rows],
        "open": [r[1] for r in rows],
        "high": [r[2] for r in rows],
        "low": [r[3] for r in rows],
        "close": [r[4] for r in rows],
        "volume": [r[5] for r in rows],
    }


# Prior-evening after-hours bar (5pm ET) plus pre-market bars from 4:00am ET
AH_BASE = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
PM_BASE = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)  # 4:00am ET


def extended():
    ah = bars([(0, 22.0, 26.0, 22.0, 23.5, 50_000)], AH_BASE)
    pm = bars(
        [
            (0, 23.5, 24.0, 23.4, 23.9, 40_000),
            (120, 23.9, 25.10, 23.8, 24.6, 80_000),
            (240, 24.6, 24.9, 24.3, 24.8, 60_000),
        ],
        PM_BASE,
    )
    return {k: ah[k] + pm[k] for k in ah}


def daily(n=60, close=21.0, vol=2_000_000.0):
    start = datetime(2026, 9, 1, 20, 0, tzinfo=timezone.utc)
    return {
        "time": [(start + timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(n)],
        "close": [close] * (n - 1) + [22.0],
        "volume": [vol] * n,
    }


def cand(**kw):
    base = {
        "symbol": "ABC",
        "conid": 1234,
        "exchange": "SMART",
        "market": "US",
        "catalyst_type": "guidance_raise",
        "headline": "ABC raises guidance",
        "summary": "",
        "event_date": "2026-12-17",
    }
    base.update(kw)
    return base


def test_phase_is_preopen_before_the_bell():
    assert resolve_phase("auto", "us", NOW_PRE) == "preopen"
    assert resolve_phase("auto", "us", US_OPEN + timedelta(minutes=20)) == "open"
    assert resolve_phase("open", "us", NOW_PRE) == "open"


def test_premarket_levels_use_only_premarket_bars_from_4am():
    pm = extended_levels(parse_bars(extended()), US_OPEN, "us")
    assert pm["pm_high"] == 25.10  # the 26.00 after-hours spike is not the pre-market high
    assert pm["ext_high"] == 26.0
    assert pm["pm_low"] == 23.4 and pm["pm_volume"] == 180_000
    assert 23.4 < pm["pm_vwap"] < 25.1


def test_us_preopen_plan_is_a_conditional_premarket_high_breakout():
    events, levels = build(
        [cand()],
        SNAP_US,
        {"1234": daily()},
        {},
        "us",
        NOW_PRE,
        0.66,
        extended={"1234": extended()},
    )
    lv = levels[0]
    assert lv["phase"] == "preopen" and lv["conditional"] is True
    assert lv["orderType"] == "buy-stop" and lv["entry"] == 25.11
    assert lv["stop"] < lv["pmVwap"] < lv["entry"]
    assert "After the 9:30 open" in lv["entryTrigger"] and "by 10:00" in lv["invalidIf"]
    assert lv["pmVolPctOfAvg"] == pytest.approx(9.0)
    e = events["events"][0]
    # gap uses the newest pre-market price, not a missing open
    assert e["gap_pct"] == pytest.approx((24.8 / 22.0 - 1) * 100, rel=1e-3)
    assert "volume_ratio_50" not in e  # pace is meaningless before the open


def test_us_preopen_fading_below_vwap_is_watch_only():
    ext = extended()
    ext["close"][-1] = 23.5
    snap = json.loads(json.dumps(SNAP_US))
    snap["1234@SMART"]["last"]["price"] = 23.5
    _, levels = build(
        [cand()], snap, {"1234": daily()}, {}, "us", NOW_PRE, 0.66, extended={"1234": ext}
    )
    assert levels[0]["entry"] is None and "Fading" in levels[0]["levelNote"]
    assert "reclaim" in levels[0]["watchPlan"]


def test_asx_preopen_gives_a_watch_plan_not_levels():
    now = datetime(2026, 12, 17, 22, 10, tzinfo=timezone.utc)  # 9:10am Sydney
    snap = {"99@ASX": {"last": {"price": 3.0}, "prior-close": {"priorClose": 3.0}}}
    _, levels = build(
        [cand(conid=99, market="ASX", exchange="ASX")], snap, {}, {}, "asx", now, 0.66
    )
    lv = levels[0]
    assert lv["phase"] == "preopen" and lv["entry"] is None
    assert "10:00 open" in lv["watchPlan"]


def test_build_scan_preopen_puts_watch_names_in_a_watchlist():
    s = Settings(account=10_000, riskPct=0.5, audusd=0.66)
    levels = [
        {
            "symbol": "XYZ",
            "levelNote": "ASX pre-open: no trading before 10:00.",
            "watchPlan": "After the 10:00 open ...",
            "phase": "preopen",
        }
    ]
    c = {
        "symbol": "XYZ",
        "market": "ASX",
        "catalyst": "contract win",
        "momentum": 4,
        "sourceUrl": "https://example.com/x",
    }
    doc = build_scan(
        "ASX pre-open",
        {},
        [c],
        s,
        levels=levels,
        phase="preopen",
        scanned_at="2026-12-17T22:20:00Z",
    )
    assert doc["noTrade"] and doc["watchlist"][0]["symbol"] == "XYZ"
    assert "Pre-open" in doc["noTradeReason"]
    assert doc["candidates"][0]["rank"] is None


def test_open_phase_scan_has_no_watchlist():
    s = Settings(account=10_000, riskPct=0.5, audusd=0.66)
    c = {"symbol": "XYZ", "market": "ASX", "momentum": 4, "watchPlan": "x"}
    doc = build_scan("ASX open", {}, [c], s, scanned_at="2026-12-17T23:40:00Z")
    assert doc["watchlist"] == []


@pytest.mark.parametrize(
    "market,day,is_open,early",
    [
        ("asx", date(2026, 12, 24), True, True),
        ("asx", date(2026, 12, 25), False, False),
        ("asx", date(2026, 12, 28), False, False),
        ("asx", date(2027, 4, 26), True, False),  # ANZAC Day substitute: ASX open
        ("us", date(2026, 12, 25), False, False),
        ("us", date(2027, 1, 18), False, False),
        ("us", date(2026, 12, 28), True, False),
        ("us", date(2026, 12, 19), False, False),  # Saturday
    ],
)
def test_market_calendar(market, day, is_open, early):
    st = status(market, day)
    assert st["open"] is is_open and st["earlyClose"] is early


def test_calendar_cli_prints_json():
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "market_calendar.py"),
            "--market",
            "us",
            "--date",
            "2026-12-25",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(r.stdout)["reason"] == "exchange holiday"


def scan_doc(grade="A"):
    return {
        "scannedAt": "2026-12-17T13:58:00Z",
        "session": "US pre-market + crypto",
        "market": {
            "mood": "risk-on",
            "summary": "ES +0.6% overnight",
            "items": [{"name": "ES fut", "value": "6,910", "change": "+0.6%"}],
        },
        "noTrade": grade not in ("A", "B"),
        "noTradeReason": None if grade in ("A", "B") else "No A or B setup.",
        "candidates": [
            {
                "rank": 1,
                "symbol": "ABC",
                "market": "US",
                "grade": grade,
                "sizeLabel": "full size",
                "orderType": "buy-stop",
                "entry": 25.11,
                "stop": 24.4,
                "partial1R": 25.82,
                "target1": 26.53,
                "broker": "IBKR",
                "catalyst": "Raised FY guidance <25%>",
                "entryTrigger": "After the 9:30 open only",
                "invalidIf": "Opens below pre-market VWAP",
                "dataStatus": "REALTIME",
                "plan": {"net_rr": 1.8, "qty": 9, "currency": "USD", "value": 226.0},
            }
        ],
        "watchlist": [
            {
                "symbol": "XYZ",
                "market": "US",
                "changePct": 7.2,
                "catalyst": "FDA nod",
                "watchPlan": "Watch the reclaim",
            }
        ],
    }


def test_telegram_golden_rings_and_escapes_html():
    text, ring = compose(scan_doc("A"))
    assert ring and text.startswith("🟢 <b>GOLDEN TRADE")
    assert "&lt;25%&gt;" in text and "<b>25.11</b>" in text
    assert "00:58 Sydney" in text and "🛑 Stop 24.4" in text and "⚖️ R:R 1.8" in text
    assert "👀 <b>Watch at the open</b>" in text and len(text) <= 4096
    assert "Research only" not in text and "Open Momentum Desk" not in text


def test_telegram_no_trade_is_silent():
    text, ring = compose(scan_doc("C"))
    assert not ring and "💤 <b>No trade" in text and "📝 <b>Paper only</b>" in text


def test_telegram_without_credentials_skips_cleanly(tmp_path):
    p = tmp_path / "scan.json"
    p.write_text(json.dumps(scan_doc("A")))
    env = {"PATH": "/usr/bin:/bin"}
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "notify_telegram.py"), "--scan-json", str(p)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert r.returncode == 0 and "not configured" in r.stdout


def test_telegram_reads_saved_settings_file(tmp_path):
    from notify_telegram import read_settings_file

    f = tmp_path / "tg.txt"
    f.write_text('{"notice":"data","data":{"botToken":"123:abc","chatId":"42","updatedAt":"x"}}\n')
    assert read_settings_file(str(f)) == ("123:abc", "42")
    assert read_settings_file(str(tmp_path / "missing")) == ("", "")
