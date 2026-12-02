"""Tests for md_core: AU broker fees, sizing and verdicts.

Expected numbers match the Momentum Desk phone app planner for the same inputs.
"""

import pytest
from md_core import Settings, plan_trade, quote_currency, side_fee


@pytest.fixture
def s():
    return Settings(account=10_000, riskPct=0.5, audusd=0.70, slipPct=0.05, krakenTier="t1")


class TestFees:
    def test_betashares_is_free(self, s):
        assert side_fee("betashares", 1000, 10.0, "taker", s) == 0

    def test_ibkr_asx_minimum_and_percent(self, s):
        assert side_fee("ibkr-asx", 100, 10.0, "taker", s) == 6.0
        assert side_fee("ibkr-asx", 1000, 20.0, "taker", s) == pytest.approx(16.0)

    def test_ibkr_us_fixed_min_and_cap(self, s):
        assert side_fee("ibkr-us", 100, 50.0, "taker", s) == 1.0
        assert side_fee("ibkr-us", 1000, 50.0, "taker", s) == pytest.approx(5.0)
        assert side_fee("ibkr-us", 1000, 0.05, "taker", s) == pytest.approx(0.5)  # 1% cap

    def test_ibkr_us_tiered(self):
        tiered = Settings(ibkrPlan="tiered")
        assert side_fee("ibkr-us", 50, 50.0, "taker", tiered) == 0.35

    def test_kraken_maker_taker_by_tier(self, s):
        assert side_fee("kraken", 1, 1000.0, "maker", s) == pytest.approx(4.0)
        assert side_fee("kraken", 1, 1000.0, "taker", s) == pytest.approx(8.0)
        t4 = Settings(krakenTier="t4")
        assert side_fee("kraken", 1, 1000.0, "taker", t4) == pytest.approx(3.5)

    def test_unknown_broker(self, s):
        with pytest.raises(ValueError):
            side_fee("commsec", 1, 1, "taker", s)

    def test_quote_currency(self):
        assert quote_currency("ibkr-us") == "USD"
        assert quote_currency("kraken", "BTC/USD") == "USD"
        assert quote_currency("kraken", "BTC/AUD") == "AUD"
        assert quote_currency("betashares") == "AUD"


class TestPlan:
    def test_betashares_go_matches_app(self, s):
        p = plan_trade("betashares", 10.0, 9.96, 10.10, s, symbol="TEST")
        assert p.qty == 1000
        assert round(p.net_win, 2) == 89.95
        assert round(p.net_loss, 2) == -49.98
        assert round(p.net_rr, 2) == 1.80
        assert p.verdict == "GO"

    def test_kraken_tier1_one_percent_target_is_skip(self, s):
        p = plan_trade("kraken", 100_000, 99_600, 101_000, s, symbol="BTC/AUD")
        assert p.qty == pytest.approx(0.02947)
        assert round(p.fees_round_trip, 2) == 23.69
        assert p.verdict == "SKIP"
        assert any("below 1" in f for f in p.fails)

    def test_ibkr_us_sizes_in_usd_matches_app(self, s):
        p = plan_trade("ibkr-us", 50.0, 49.80, 50.50, s, symbol="XYZ")
        assert p.currency == "USD"
        assert p.qty == 132
        assert round(p.net_win, 2) == 57.37
        assert round(p.net_loss, 2) == -34.99

    def test_loss_never_exceeds_budget(self, s):
        for broker in ("betashares", "ibkr-asx", "ibkr-us", "kraken"):
            p = plan_trade(broker, 25.0, 24.85, 25.25, s)
            budget = s.account * s.riskPct / 100 * (s.audusd if p.currency == "USD" else 1)
            assert -p.net_loss <= budget + 1e-6

    def test_no_margin(self, s):
        p = plan_trade("betashares", 100.0, 99.95, 101.0, s)
        assert p.value <= s.account + 1e-9

    def test_wide_stop_is_skip(self, s):
        p = plan_trade("betashares", 10.0, 9.50, 11.00, s)
        assert p.verdict == "SKIP"
        assert any("max 4.0%" in f for f in p.fails)

    def test_structural_stop_sizes_down_instead_of_skipping(self, s):
        tight = plan_trade("betashares", 10.0, 9.96, 10.08, s)
        wide = plan_trade("betashares", 10.0, 9.80, 10.40, s)
        assert wide.verdict == "GO" and wide.qty < tight.qty
        assert -wide.net_loss <= s.account * s.riskPct / 100 + 1e-6

    def test_risk_mult_halves_size(self, s):
        full = plan_trade("betashares", 10.0, 9.80, 10.40, s)
        half = plan_trade("betashares", 10.0, 9.80, 10.40, s, risk_mult=0.5)
        assert half.qty == pytest.approx(full.qty / 2, abs=1)

    def test_bad_levels(self, s):
        assert plan_trade("betashares", 10.0, 10.5, 11.0, s).verdict == "SKIP"
        assert plan_trade("betashares", 0, 1, 2, s).verdict == "SKIP"

    def test_lock_forces_skip(self, s):
        p = plan_trade("betashares", 10.0, 9.96, 10.10, s, locked=True)
        assert p.verdict == "SKIP"

    def test_settings_from_dict_ignores_junk(self):
        st = Settings.from_dict(
            {"account": "5000", "riskPct": "abc", "krakenTier": "t2", "unknown": 1}
        )
        assert st.account == 5000 and st.riskPct == 0.5 and st.krakenTier == "t2"
