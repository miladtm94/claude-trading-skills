"""Tests for replay_outcomes: fills, partials, stop-first ambiguity and the CLI."""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from replay_outcomes import bars_from, replay, replay_scan

SCRIPTS = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
SCAN_AT = T0 - timedelta(minutes=2)


def resp(rows):
    return {
        "time": [
            (T0 + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(len(rows))
        ],
        "open": [r[0] for r in rows],
        "high": [r[1] for r in rows],
        "low": [r[2] for r in rows],
        "close": [r[3] for r in rows],
        "volume": [1000] * len(rows),
    }


PLAN = {"entry": 10.0, "stop": 9.8, "partial1R": 10.2, "target1": 10.4, "orderType": "buy-stop"}


def test_breakout_partial_then_target_is_1_5r():
    bars = bars_from(
        resp(
            [
                (9.9, 9.95, 9.85, 9.9),
                (9.95, 10.05, 9.9, 10.0),
                (10.0, 10.25, 9.95, 10.2),
                (10.2, 10.45, 10.1, 10.4),
            ]
        )
    )
    out = replay(PLAN, bars, SCAN_AT)
    assert out["result"] == "TARGET" and out["r"] == 1.5


def test_stop_assumed_first_when_bar_hits_both():
    bars = bars_from(resp([(10.0, 10.5, 9.7, 10.0)]))
    out = replay(PLAN, bars, SCAN_AT)
    assert out["result"] == "STOP" and out["r"] == -1.0


def test_partial_then_breakeven_stop_is_half_r():
    bars = bars_from(resp([(10.0, 10.25, 9.95, 10.2), (10.1, 10.15, 9.9, 9.95)]))
    out = replay(PLAN, bars, SCAN_AT)
    assert out["result"] == "PARTIAL_THEN_STOP" and out["r"] == 0.5


def test_no_fill_and_market_and_limit_orders():
    bars = bars_from(resp([(9.9, 9.95, 9.85, 9.9)]))
    assert replay(PLAN, bars, SCAN_AT)["result"] == "NO_FILL"
    mkt = dict(PLAN, orderType="market")
    assert replay(mkt, bars, SCAN_AT)["fillPrice"] == 9.9
    lim = dict(PLAN, orderType="limit")
    bars = bars_from(resp([(10.3, 10.35, 10.1, 10.2), (10.2, 10.2, 9.99, 10.1)]))
    assert replay(lim, bars, SCAN_AT)["fillTime"].endswith("15:05:00Z")


def test_replay_scan_and_cli(tmp_path):
    scan = {
        "scannedAt": SCAN_AT.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": "US open",
        "candidates": [
            dict(PLAN, symbol="AAA", conid=1, grade="A", rank=1),
            {"symbol": "BBB", "rejectReason": "x"},
        ],
    }
    intraday = {"1": resp([(10.0, 10.5, 9.95, 10.45), (10.4, 10.5, 10.3, 10.4)])}
    out = replay_scan(scan, intraday)
    assert out["candidates"][0]["result"] == "TARGET" and out["byGrade"]["A"]["totalR"] == 1.5
    assert out["candidates"][1]["result"] == "NO_DATA"
    (tmp_path / "s.json").write_text(json.dumps(scan))
    (tmp_path / "i.json").write_text(json.dumps(intraday))
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "replay_outcomes.py"),
            "--scan-json",
            str(tmp_path / "s.json"),
            "--intraday-json",
            str(tmp_path / "i.json"),
            "--output",
            str(tmp_path / "o.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "o.json").read_text())["candidates"][0]["r"] == 1.5
