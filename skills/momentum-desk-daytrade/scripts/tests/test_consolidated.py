"""Consolidated schedule: session slots, crypto setups, crypto grading and log export."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from build_scan import build as build_scan
from crypto_features import build as crypto_build
from crypto_features import rsi
from export_logs import export, read_jsonl
from md_core import Settings
from session_slot import slot_for


@pytest.mark.parametrize(
    "market,now,slot,phase,doc,replay",
    [
        # 9:37am Sydney Fri 18 Dec 2026 (AEDT) -> ASX pre-open
        ("asx", "2026-12-17T22:37:00Z", "pre", "preopen", "scans/2026-12-18-asx-pre", False),
        ("asx", "2026-12-17T23:37:00Z", "open", "open", "scans/2026-12-18-asx-open", False),
        ("asx", "2026-12-18T00:37:00Z", "mid", "open", "scans/2026-12-18-asx-mid", True),
        # 8:50am New York Thu 17 Dec (EST) -> US pre-market, dated by the NY day
        ("us", "2026-12-17T13:50:00Z", "pre", "preopen", "scans/2026-12-17-us-pre", False),
        ("us", "2026-12-17T14:50:00Z", "open", "open", "scans/2026-12-17-us-open", False),
        ("us", "2026-12-17T15:50:00Z", "mid", "open", "scans/2026-12-17-us-mid", True),
        # June: EDT and AEST, the US scans straddle Sydney midnight but share a date
        ("us", "2027-06-15T12:50:00Z", "pre", "preopen", "scans/2027-06-15-us-pre", False),
        ("us", "2027-06-15T14:50:00Z", "mid", "open", "scans/2027-06-15-us-mid", True),
    ],
)
def test_stock_slots(market, now, slot, phase, doc, replay):
    s = slot_for(market, datetime.fromisoformat(now.replace("Z", "+00:00")))
    assert (s["slot"], s["phase"], s["docId"], s["replay"]) == (slot, phase, doc, replay)
    assert s["run"] is True


def test_holiday_says_do_not_run():
    s = slot_for("asx", datetime(2026, 12, 27, 22, 37, tzinfo=timezone.utc))  # Mon 28 Dec
    assert s["run"] is False and s["closedReason"] == "exchange holiday"


@pytest.mark.parametrize(
    "now,slot",
    [
        ("2026-12-17T20:47:00Z", "am"),
        ("2026-12-18T04:47:00Z", "pm"),
        ("2026-12-18T10:47:00Z", "eve"),
    ],
)
def test_crypto_slots(now, slot):
    s = slot_for("crypto", datetime.fromisoformat(now.replace("Z", "+00:00")))
    assert s["slot"] == slot and s["run"] and s["docId"].endswith(f"-crypto-{slot}")


T0 = 1_797_000_000


def kraken_rows(closes, vols=None, spread=0.004):
    rows = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        hi, lo = max(o, c) * (1 + spread), min(o, c) * (1 - spread)
        v = (vols or [100.0] * len(closes))[i]
        rows.append(
            [T0 + 3600 * i, str(o), str(hi), str(lo), str(c), str((hi + lo + c) / 3), str(v), 50]
        )
    return rows


def test_rsi_bounds():
    r = rsi([float(x) for x in range(1, 40)])
    assert r[-1] == 100.0 and r[5] is None


def test_crypto_breakout_gets_buy_stop_above_24h_high():
    closes = [100.0] * 168 + [100 + 0.25 * i for i in range(24)]  # +6% grind into the high
    vols = [100.0] * 168 + [300.0] * 24
    levels, cands = crypto_build({"ABCUSD": kraken_rows(closes, vols, spread=0.001)})
    lv, c = levels[0], cands[0]
    assert lv["setup"] == "24h-high breakout" and lv["orderType"] == "buy-stop"
    assert lv["entry"] > lv["high24h"] and lv["stop"] < lv["vwap24h"]
    assert 0.5 <= (lv["entry"] - lv["stop"]) / lv["entry"] * 100 <= 4
    assert c["setup"] == "momentum" and c["momentum"] == 5 and c["market"] == "CRYPTO"


def test_crypto_dip_reversal_needs_the_turn():
    fall = [100 - 0.9 * i for i in range(20)]  # ~-17% slide, RSI deeply oversold
    base = [100.0] * 160 + fall
    flat = base + [fall[-1]] * 2
    levels, _ = crypto_build({"DIPUSD": kraken_rows(flat, spread=0.002)})
    assert "entry" not in levels[0]
    assert "Dip watch" in levels[0]["levelNote"] and "watchPlan" in levels[0]
    turned = base + [fall[-1] * 1.004, fall[-1] * 1.012]
    levels, cands = crypto_build({"DIPUSD": kraken_rows(turned, spread=0.002)})
    lv = levels[0]
    assert lv["setup"].startswith("dip reversal") and lv["stop"] < lv["entry"]
    assert cands[0]["setup"] == "dip-reversal"


def test_crypto_without_regime_is_capped_at_b():
    s = Settings(account=10_000, riskPct=0.5, audusd=0.66)
    c = {"symbol": "ABCUSD", "market": "CRYPTO", "momentum": 5, "catalyst": "ETF inflows",
         "sourceUrl": "https://example.com", "broker": "Kraken"}  # fmt: skip
    lv = [{"symbol": "ABCUSD", "entry": 100.0, "stop": 98.0, "partial1R": 102.0,
           "target1": 106.0, "orderType": "buy-stop", "dataStatus": "REALTIME"}]  # fmt: skip
    doc = build_scan("Crypto morning", {}, [c], s, levels=lv, scanned_at="2026-12-18T21:00:00Z")
    ranked = [x for x in doc["candidates"] if x.get("rank")]
    assert ranked and ranked[0]["grade"] in ("B", "C")
    assert "Crypto regime not measured." in ranked[0]["gradeNotes"]


def test_export_logs_writes_json_and_digest(tmp_path: Path):
    now = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)
    scan = {"scannedAt": "2026-12-18T01:00:00Z", "session": "ASX midday", "noTrade": True,
            "noTradeReason": "Nothing clean.", "candidates": [], "notes": "n"}  # fmt: skip
    old = dict(scan, scannedAt=(now - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    jl = tmp_path / "scans.jsonl"
    jl.write_text(
        "\n".join(
            json.dumps({"id": i, "data": d, "version": 1})
            for i, d in (("2026-12-18-asx-mid", scan), ("2026-12-08-asx", old))
        )
    )
    files = export(read_jsonl(str(jl)), [], tmp_path / "out", 3, now)
    assert files == ["2026-12/2026-12-18-asx-mid.json", "2026-12/2026-12-18.md"]
    md = (tmp_path / "out/2026-12/2026-12-18.md").read_text()
    assert "12:00 Sydney · ASX midday" in md and "No trade: Nothing clean." in md
