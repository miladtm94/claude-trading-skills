"""Tests for build_scan: filters, EP gating, ranking and document shape."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from build_scan import build, validate
from md_core import Settings

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
EP_SCRIPT = REPO / "skills/stockbee-episodic-pivot-analyzer/scripts/analyze_ep.py"


def cand(symbol, market="ASX", broker="Betashares", **kw):
    base = {
        "symbol": symbol,
        "market": market,
        "broker": broker,
        "catalyst": "news",
        "sourceUrl": "https://example.com/a",
        "priceAtScan": 10.0,
        "changePct": 6.0,
        "momentum": 4,
        "entry": 10.0,
        "stop": 9.96,
        "target1": 10.10,
        "entryTrigger": "break of 10.00",
        "invalidIf": "loses VWAP",
        "confidence": "high",
    }
    base.update(kw)
    return base


def ep(symbol, state, score):
    return {"symbol": symbol, "state": state, "ep_type": "EARNINGS_EP", "composite_score": score}


@pytest.fixture
def s():
    return Settings(account=10_000, riskPct=0.5, audusd=0.7)


def test_ranks_best_three_by_ep_state_then_score(s):
    cands = [cand(x) for x in ("AAA", "BBB", "CCC", "DDD")]
    report = {
        "results": [
            ep("AAA", "DAY1_WATCH", 90),
            ep("BBB", "ACTIONABLE_DAY1", 86),
            ep("CCC", "ACTIONABLE_DAY1", 92),
            ep("DDD", "DAY1_WATCH", 76),
        ]
    }
    doc = build("ASX open", {}, cands, s, ep_report=report, scanned_at="2026-12-01T00:00:00Z")
    ranked = [(c["symbol"], c["rank"]) for c in doc["candidates"] if c["rank"]]
    assert ranked == [("CCC", 1), ("BBB", 2), ("AAA", 3)]
    ddd = next(c for c in doc["candidates"] if c["symbol"] == "DDD")
    assert ddd["rank"] is None and "top 3" in ddd["rejectReason"]
    assert doc["noTrade"] is False
    aaa = next(c for c in doc["candidates"] if c["symbol"] == "AAA")
    assert aaa["confidence"] == "medium"  # DAY1_WATCH capped


def test_ep_states_that_must_not_be_chased(s):
    report = {"results": [ep("AAA", "DELAYED_EP_WATCH", 80), ep("BBB", "CATALYST_WATCH", 60)]}
    doc = build("x", {}, [cand("AAA"), cand("BBB"), cand("CCC")], s, ep_report=report)
    reasons = {c["symbol"]: c["rejectReason"] for c in doc["candidates"]}
    assert "DELAYED_EP_WATCH" in reasons["AAA"]
    assert "CATALYST_WATCH" in reasons["BBB"]
    assert "Not scored" in reasons["CCC"]
    assert doc["noTrade"] is True and doc["noTradeReason"]


def test_hard_filters(s):
    cands = [
        cand("UP", changePct=25),
        cand("PENNY", market="US", broker="IBKR", priceAtScan=3),
        cand("WIDE", stop=9.8),
        cand("WEAK", momentum=3),
        cand("NOLEV", entry=None),
    ]
    doc = build("x", {}, cands, s)
    reasons = {c["symbol"]: c["rejectReason"] for c in doc["candidates"]}
    assert "chasing" in reasons["UP"]
    assert "Penny" in reasons["PENNY"]
    assert "max 0.7%" in reasons["WIDE"]
    assert "below 4" in reasons["WEAK"]
    assert "levels" in reasons["NOLEV"]


def test_crypto_regime_gate_and_fees(s):
    btc = cand(
        "BTC/AUD",
        market="crypto",
        broker="Kraken",
        entry=100000,
        stop=99600,
        target1=101000,
        priceAtScan=100000,
    )
    doc = build(
        "x", {"items": []}, [btc], s, regime_report={"composite": {"score": 30, "zone": "RISK_OFF"}}
    )
    assert "regime" in doc["candidates"][0]["rejectReason"]
    assert doc["market"]["items"][-1]["name"] == "Crypto regime"
    doc = build("x", {}, [btc], s, regime_report={"composite": {"score": 70}})
    assert "below 1" in doc["candidates"][0]["rejectReason"]  # Kraken t1 fee math


def test_strips_non_https_urls_and_validates(s):
    doc = build("x", {}, [cand("AAA", sourceUrl="javascript:alert(1)")], s)
    assert doc["candidates"][0]["sourceUrl"] is None
    validate(doc)
    bad = dict(doc, candidates=[dict(doc["candidates"][0], rank=1, entry=None)])
    with pytest.raises(ValueError):
        validate(bad)


def test_cli_with_real_ep_analyzer(tmp_path, s):
    """Web-researched numbers go into the EP analyzer offline, then into build_scan."""
    events = {
        "events": [
            {
                "symbol": "ABC",
                "event_date": "2026-12-01",
                "catalyst_type": "guidance_raise",
                "headline": "ABC beats and raises FY guidance",
                "summary": "Raised revenue guidance",
                "gap_pct": 7.5,
                "day_gain_pct": 8.0,
                "volume": 4_000_000,
                "volume_ratio_50": 5.0,
                "close_location_pct": 80,
                "risk_pct_to_low": 4.0,
                "close": 10.0,
                "dollar_volume": 40_000_000,
                "prior_20d_return_pct": -5.0,
                "market_cap": 2e9,
            }
        ]
    }
    (tmp_path / "events.json").write_text(json.dumps(events))
    subprocess.run(
        [
            sys.executable,
            str(EP_SCRIPT),
            "--events-json",
            str(tmp_path / "events.json"),
            "--output-dir",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
    )
    report = next(tmp_path.glob("stockbee_episodic_pivot_*.json"))
    state = json.loads(report.read_text())["results"][0]["state"]
    (tmp_path / "c.json").write_text(
        json.dumps([cand("ABC", market="US", broker="IBKR", entry=10.0, stop=9.95, target1=10.10)])
    )
    (tmp_path / "m.json").write_text(json.dumps({"mood": "mixed"}))
    out = tmp_path / "scan.json"
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_scan.py"),
            "--session",
            "US",
            "--market-json",
            str(tmp_path / "m.json"),
            "--candidates-json",
            str(tmp_path / "c.json"),
            "--ep-report",
            str(report),
            "--output",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    abc = doc["candidates"][0]
    assert abc["epState"] == state
    assert (abc["rank"] == 1) == (state in ("ACTIONABLE_DAY1", "DAY1_WATCH"))


def test_cli_reports_bad_input(tmp_path):
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_scan.py"),
            "--session",
            "x",
            "--market-json",
            str(tmp_path / "missing.json"),
            "--candidates-json",
            str(tmp_path / "missing.json"),
            "--output",
            str(tmp_path / "o.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1 and "error" in r.stderr


def test_levels_fill_missing_fields_and_cap_confidence(s):
    c = {
        "symbol": "AAA",
        "market": "ASX",
        "broker": "Betashares",
        "catalyst": "news",
        "momentum": 4,
        "confidence": "high",
    }
    levels = [
        {
            "symbol": "AAA",
            "entry": 10.0,
            "stop": 9.96,
            "target1": 10.1,
            "last": 9.98,
            "changePct": 6.0,
            "relVolPace": 4.2,
            "dataStatus": "DELAYED",
            "entryTrigger": "Break above opening-range high",
            "levelNote": "delayed",
        }
    ]
    doc = build("x", {}, [c], s, levels=levels)
    a = doc["candidates"][0]
    assert a["rank"] == 1 and a["entry"] == 10.0 and a["relVol"] == 4.2
    assert a["confidence"] == "medium" and a["dataStatus"] == "DELAYED"


def test_researched_levels_win_over_ibkr_levels(s):
    c = {
        "symbol": "AAA",
        "market": "ASX",
        "entry": 10.0,
        "stop": 9.97,
        "target1": 10.1,
        "momentum": 4,
    }
    doc = build("x", {}, [c], s, levels=[{"symbol": "AAA", "entry": 11, "stop": 10, "target1": 12}])
    assert doc["candidates"][0]["entry"] == 10.0


def test_asx_defaults_to_betashares_and_ibkr_when_named(s):
    a = {
        "symbol": "AAA",
        "market": "ASX",
        "entry": 10.0,
        "stop": 9.96,
        "target1": 10.1,
        "momentum": 4,
    }
    b = dict(a, symbol="BBB", broker="IBKR")
    doc = build("x", {}, [a, b], s)
    by = {c["symbol"]: c for c in doc["candidates"]}
    assert by["AAA"]["broker"] == "Betashares" and by["AAA"]["plan"]["fees_round_trip"] == 0
    assert by["BBB"]["plan"]["fees_round_trip"] >= 12.0  # IBKR ASX minimum A$6 per side
