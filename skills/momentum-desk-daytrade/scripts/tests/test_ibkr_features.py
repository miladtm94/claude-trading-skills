"""Tests for ibkr_features using the IBKR connector's real response shapes."""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from ibkr_features import (
    build,
    daily_stats,
    parse_bars,
    parse_snapshot,
    round_tick,
    session_fraction,
    suggest_levels,
)

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
# 1 Dec 2026, 10:45am Sydney (AEDT = UTC+11) -> 23:45 UTC on 30 Nov
NOW = datetime(2026, 11, 30, 23, 45, tzinfo=timezone.utc)
OPEN_UTC = datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)

SNAP = {
    "4700220@ASX": {
        "volume": {"volume": 2_000_000.0},
        "high": {"high": 3.23},
        "low": {"low": 2.9},
        "last": {"price": 3.18, "ts": 1, "halted": False, "is_close": False},
        "top-status": {"status": "REALTIME"},
        "change": {"change": 0.46, "change_pct": 16.91},
        "prior-close": {"priorClose": 2.72},
        "open": {"open": 0.0},
    }
}


def daily(n=60, close=2.5, vol=1_000_000.0):
    start = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
    times = [(start + timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(n)]
    return {
        "time": times,
        "open": [close] * n,
        "high": [close] * n,
        "low": [close] * n,
        "close": [close] * (n - 1) + [2.72],
        "volume": [vol] * n,
    }


def intraday():
    bars = [
        (0, 3.10, 3.20, 3.08, 3.17, 300_000.0),
        (5, 3.17, 3.22, 3.03, 3.05, 300_000.0),
        (10, 3.05, 3.08, 3.00, 3.06, 100_000.0),
        (15, 3.06, 3.12, 3.05, 3.10, 100_000.0),
        (40, 3.10, 3.19, 3.09, 3.18, 100_000.0),
    ]
    return {
        "time": [
            (OPEN_UTC + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ") for m, *_ in bars
        ],
        "open": [b[1] for b in bars],
        "high": [b[2] for b in bars],
        "low": [b[3] for b in bars],
        "close": [b[4] for b in bars],
        "volume": [b[5] for b in bars],
    }


def cand(**kw):
    base = {
        "symbol": "SLX",
        "conid": 4700220,
        "exchange": "ASX",
        "market": "ASX",
        "catalyst_type": "major_contract",
        "headline": "SLX wins contract",
        "summary": "",
        "event_date": "2026-12-01",
    }
    base.update(kw)
    return base


def test_parse_snapshot_treats_zero_and_empty_as_missing():
    s = parse_snapshot(SNAP["4700220@ASX"])
    assert s["open"] is None and s["prior_close"] == 2.72 and s["status"] == "REALTIME"
    assert parse_snapshot({"prior-close": {}})["prior_close"] is None


def test_session_fraction():
    assert session_fraction("asx", NOW) == pytest.approx(45 / 360)
    assert session_fraction("asx", OPEN_UTC - timedelta(hours=1)) == 0.0


def test_tick_rounding():
    assert round_tick(3.2001, "ASX", up=True) == 3.21
    assert round_tick(1.2349, "ASX", up=False) == 1.23
    assert round_tick(1.2351, "ASX", up=True) == 1.24
    assert round_tick(0.0555, "ASX", up=True) == 0.056
    assert round_tick(50.004, "US", up=True) == 50.01


def test_build_computes_ep_fields_and_levels():
    events, levels = build(
        [cand()], SNAP, {"4700220": daily()}, {"4700220": intraday()}, "asx", NOW, 0.67
    )
    e = events["events"][0]
    assert e["gap_pct"] == pytest.approx((3.10 / 2.72 - 1) * 100, rel=1e-3)
    assert e["day_gain_pct"] == pytest.approx((3.18 / 2.72 - 1) * 100, rel=1e-3)
    assert e["volume_ratio_50"] == pytest.approx(2_000_000 / (1_000_000 * 45 / 360), rel=1e-3)
    assert e["dollar_volume"] == pytest.approx(2_000_000 * 3.18 * 0.67, rel=1e-3)
    lv = levels[0]
    assert lv["orHigh"] == 3.22 and lv["orLow"] == 3.00
    assert lv["entry"] == 3.23 and lv["orderType"] == "buy-stop"
    assert lv["stop"] < lv["vwap"] < lv["entry"]
    risk = lv["entry"] - lv["stop"]
    assert lv["target1"] == pytest.approx(lv["entry"] + 2 * risk, abs=0.011)
    assert lv["partial1R"] == pytest.approx(lv["entry"] + risk, abs=0.011)
    assert lv["dataStatus"] == "REALTIME"


def test_below_vwap_gives_no_levels():
    lv = suggest_levels({"or_high": 10.0, "vwap": 10.5}, 9.9, "US")
    assert lv["entry"] is None and "below VWAP" in lv["levelNote"]


def test_delayed_data_is_flagged():
    snap = json.loads(json.dumps(SNAP))
    snap["4700220@ASX"]["top-status"]["status"] = "DELAYED"
    _, levels = build([cand()], snap, {}, {"4700220": intraday()}, "asx", NOW, 0.67)
    assert "not real-time" in levels[0]["levelNote"]


def test_end_to_end_through_ep_analyzer_and_build_scan(tmp_path):
    files = {
        "c.json": [cand()],
        "s.json": SNAP,
        "d.json": {"4700220": daily()},
        "i.json": {"4700220": intraday()},
    }
    for name, data in files.items():
        (tmp_path / name).write_text(json.dumps(data))
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "ibkr_features.py"),
            "--session",
            "asx",
            "--candidates-json",
            str(tmp_path / "c.json"),
            "--snapshot-json",
            str(tmp_path / "s.json"),
            "--daily-json",
            str(tmp_path / "d.json"),
            "--intraday-json",
            str(tmp_path / "i.json"),
            "--now",
            "2026-11-30T23:45:00Z",
            "--events-out",
            str(tmp_path / "ev.json"),
            "--levels-out",
            str(tmp_path / "lv.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    ep = REPO / "skills/stockbee-episodic-pivot-analyzer/scripts/analyze_ep.py"
    subprocess.run(
        [
            sys.executable,
            str(ep),
            "--events-json",
            str(tmp_path / "ev.json"),
            "--output-dir",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
    )
    report = json.loads(next(tmp_path.glob("stockbee_episodic_pivot_*.json")).read_text())
    assert report["results"][0]["symbol"] == "SLX"
    assert report["results"][0]["state"] in {
        "ACTIONABLE_DAY1",
        "DAY1_WATCH",
        "DELAYED_EP_WATCH",
        "CATALYST_WATCH",
        "REJECT",
    }


def test_holding_above_opening_range_buys_now():
    # NWL on 2 Dec 2026: OR high 6.60, VWAP 6.486, last 6.69
    lv = suggest_levels({"or_high": 6.60, "vwap": 6.4859}, 6.69, "US")
    assert lv["orderType"] == "market" and lv["entry"] == 6.69
    assert lv["stop"] == 6.47 and lv["partial1R"] == 6.91 and lv["target1"] == 7.13


def test_extended_open_waits_for_pullback():
    lv = suggest_levels({"or_high": 10.0, "vwap": 10.2}, 10.8, "US")
    assert lv["orderType"] == "limit" and lv["entry"] == 10.24
    assert lv["stop"] == 10.18 and "Extended" in lv["levelNote"]


def test_minimum_stop_distance():
    lv = suggest_levels({"or_high": 10.0, "vwap": 9.99}, 10.0, "US")
    assert lv["entry"] == 10.01 and lv["stop"] == 9.95


def test_daily_file_with_close_and_volume_only():
    d = daily()
    slim = {k: d[k] for k in ("time", "close", "volume")}
    full = daily_stats(parse_bars(d), OPEN_UTC)
    assert daily_stats(parse_bars(slim), OPEN_UTC) == full
