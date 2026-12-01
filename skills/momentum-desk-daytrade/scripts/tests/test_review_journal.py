"""Tests for review_journal: P&L in AUD, stats and circuit breaker."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from md_core import Settings
from review_journal import circuit_breaker, closed_trades, manual_records, pnl_aud, review

SCRIPTS = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)  # Wed 2 Dec 2pm Sydney


def trade(
    i,
    entry,
    exit_,
    qty=100,
    closed="2026-12-02T01:00:00Z",
    broker="betashares",
    fees=0.0,
    fx=1.0,
    followed=True,
):
    return {
        "id": f"t{i}",
        "symbol": f"S{i}",
        "broker": broker,
        "qty": qty,
        "entry": entry,
        "stop": entry * 0.995,
        "target": entry * 1.01,
        "exit": exit_,
        "fees": fees,
        "fx": fx,
        "followed": followed,
        "createdAt": closed,
        "closedAt": closed,
    }


@pytest.fixture
def s():
    return Settings(account=10_000, maxLosses=2, revengeMinutes=30)


def test_pnl_net_of_fees_and_in_aud():
    assert pnl_aud(trade(1, 10, 10.1, fees=2)) == pytest.approx(8.0)
    assert pnl_aud(trade(1, 50, 50.5, qty=10, fees=2, fx=0.7)) == pytest.approx(3 / 0.7)
    assert pnl_aud({"entry": 1, "qty": 1, "exit": None}) is None


def test_open_trades_are_excluded():
    j = [trade(1, 10, 10.1), {**trade(2, 10, None)}]
    assert [t["id"] for t in closed_trades(j)] == ["t1"]


def test_allowed_when_clean(s):
    b = circuit_breaker(closed_trades([trade(1, 10, 10.1)]), s, NOW)
    assert b["state"] == "TRADING_ALLOWED" and b["until"] is None


def test_two_losses_today_halts_until_tomorrow(s):
    j = [trade(1, 10, 9.95, closed="2026-12-01T23:30:00Z"), trade(2, 10, 9.95)]
    b = circuit_breaker(closed_trades(j), s, NOW)
    assert b["state"] == "HALTED"
    assert b["until"] == "2026-12-02T13:00:00Z"  # midnight Sydney (AEDT)


def test_daily_loss_limit(s):
    j = [trade(1, 10, 8.0, qty=101)]  # -202 AUD > 2% of 10k
    b = circuit_breaker(closed_trades(j), s, NOW)
    assert b["state"] == "HALTED" and any("Daily loss" in r for r in b["reasons"])


def test_streak_cooldown_spans_days(s):
    j = [
        trade(1, 10, 9.95, closed="2026-11-30T23:00:00Z"),
        trade(2, 10, 9.95, closed="2026-12-01T05:00:00Z"),
    ]
    b = circuit_breaker(closed_trades(j), s, NOW)
    assert b["state"] == "COOLDOWN" and "in a row" in b["reasons"][0]


def test_revenge_window(s):
    j = [trade(1, 10, 9.95, closed="2026-12-02T02:45:00Z")]
    b = circuit_breaker(closed_trades(j), s, NOW)
    assert b["state"] == "COOLDOWN" and b["until"] == "2026-12-02T03:15:00Z"


def test_weekly_and_monthly_halts(s):
    j = [trade(1, 10, 5.0, qty=110, closed="2026-11-30T01:00:00Z")]  # -550 Monday
    b = circuit_breaker(closed_trades(j), s, NOW)
    assert b["state"] == "HALTED" and any("Week-to-date" in r for r in b["reasons"])
    j = [trade(1, 10, 5.0, qty=170, closed="2026-12-01T01:00:00Z")]  # -850 this month
    b = circuit_breaker(closed_trades(j), Settings(account=10_000, weeklyLossPct=50), NOW)
    assert any("Month-to-date" in r for r in b["reasons"])


def test_review_stats_and_insights(s):
    j = [
        trade(1, 10, 10.1, closed="2026-11-25T01:00:00Z"),
        trade(2, 10, 9.95, followed=False, closed="2026-11-26T01:00:00Z"),
        trade(3, 10, 9.95, broker="kraken", closed="2026-11-27T01:00:00Z"),
        trade(4, 10, 9.95, broker="kraken", closed="2026-11-28T01:00:00Z"),
        trade(5, 10, 9.95, broker="kraken", closed="2026-11-29T01:00:00Z"),
    ]
    rev = review(j, s, NOW)
    a = rev["overall"]
    assert a["trades"] == 5 and a["winRate"] == 20.0
    assert a["net"] == pytest.approx(10 - 20)
    assert a["planFollowedPct"] == 80.0
    assert any("Kraken" in i for i in rev["insights"])
    assert any("plan was broken" in i for i in rev["insights"])
    json.dumps(rev, allow_nan=False)


def test_manual_records_for_trader_memory_core():
    recs = manual_records([trade(1, 10, 10.1, broker="kraken")])
    assert recs[0]["thesis_type"] == "pivot_breakout"
    assert recs[0]["ticker"] == "S1" and recs[0]["stop_loss"] < recs[0]["entry_price"]


def test_cli(tmp_path):
    (tmp_path / "j.json").write_text(json.dumps({"docs": [trade(1, 10, 10.1)]}))
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "review_journal.py"),
            "--journal-json",
            str(tmp_path / "j.json"),
            "--as-of",
            "2026-12-02T03:00:00Z",
            "--output-dir",
            str(tmp_path),
            "--export-theses",
            str(tmp_path / "theses.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "momentum_desk_review_2026-12-02.json").exists()
    assert json.loads((tmp_path / "theses.json").read_text())[0]["ticker"] == "S1"
