"""Momentum Desk core calculations: AU broker fees, risk sizing and trade verdicts.

Pure standard-library module shared by plan_trade.py, build_scan.py and
review_journal.py. Mirrors the Momentum Desk phone app's planner so that a
scan written by Claude and the numbers the trader sees on the phone agree.

All money is in the instrument's quote currency unless a name ends in ``_aud``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

# Kraken Pro AU spot fees per side, percent (maker, taker). Checked 2026-11-30.
KRAKEN_TIERS: dict[str, tuple[float, float]] = {
    "t1": (0.40, 0.80),
    "t2": (0.30, 0.60),
    "t3": (0.22, 0.38),
    "t4": (0.20, 0.35),
}
BROKERS = ("betashares", "ibkr-asx", "ibkr-us", "kraken")
STATE_PRIORITY = {
    "ACTIONABLE_DAY1": 0,
    "DAY1_WATCH": 1,
    "DELAYED_EP_WATCH": 2,
    "CATALYST_WATCH": 3,
    "REJECT": 4,
}
RANKABLE_EP_STATES = {"ACTIONABLE_DAY1", "DAY1_WATCH"}
# Grade -> fraction of the normal risk budget. C setups are paper-only (sized at
# half risk so the plan shows realistic numbers, but never meant to be placed).
GRADE_RISK = {"A": 1.0, "B": 0.5, "C": 0.5}


@dataclass
class Settings:
    """Trader settings; field names match the Momentum Desk settings document."""

    account: float = 10_000.0  # AUD
    riskPct: float = 0.5
    dailyLossPct: float = 2.0
    weeklyLossPct: float = 5.0
    monthlyLossPct: float = 8.0
    maxLosses: int = 2
    revengeMinutes: int = 30
    audusd: float = 0.67
    slipPct: float = 0.05
    krakenTier: str = "t1"
    ibkrPlan: str = "fixed"
    maxStopPct: float = 4.0  # structural stops (VWAP / opening range); size shrinks instead
    minNetRR: float = 1.5
    targetR: float = 2.0  # final target as a multiple of the entry-to-stop risk

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Settings:
        base = cls()
        if not data:
            return base
        for key in base.__dataclass_fields__:
            if key in data and data[key] not in (None, ""):
                current = getattr(base, key)
                value = data[key]
                if isinstance(current, (int, float)) and not isinstance(current, bool):
                    try:
                        value = type(current)(float(value))
                    except (TypeError, ValueError):
                        continue
                    if not math.isfinite(float(value)):
                        continue
                setattr(base, key, value)
        return base


def quote_currency(broker: str, symbol: str = "") -> str:
    if broker == "ibkr-us":
        return "USD"
    if broker == "kraken":
        sym = symbol.upper()
        return "USD" if sym.endswith(("USD", "USDT", "USDC")) else "AUD"
    return "AUD"


def side_fee(broker: str, qty: float, price: float, kind: str, s: Settings) -> float:
    """Fee for one side of a trade, in quote currency. ``kind`` is maker or taker."""
    if qty <= 0 or price <= 0:
        return 0.0
    value = qty * price
    if broker == "betashares":
        return 0.0
    if broker == "ibkr-asx":
        return max(6.0, value * 0.0008)
    if broker == "ibkr-us":
        if s.ibkrPlan == "tiered":
            fee = max(0.35, qty * 0.0035)
        else:
            fee = max(1.0, qty * 0.005)
        return min(fee, value * 0.01)
    if broker == "kraken":
        maker, taker = KRAKEN_TIERS.get(s.krakenTier, KRAKEN_TIERS["t1"])
        return value * (maker if kind == "maker" else taker) / 100.0
    raise ValueError(f"unknown broker: {broker}")


def scenario(
    broker: str,
    qty: float,
    entry: float,
    exit_price: float,
    entry_kind: str,
    exit_kind: str,
    s: Settings,
) -> dict[str, float]:
    slip = (qty * entry + qty * exit_price) * s.slipPct / 100.0
    fees = side_fee(broker, qty, entry, entry_kind, s) + side_fee(
        broker, qty, exit_price, exit_kind, s
    )
    gross = qty * (exit_price - entry)
    return {"gross": gross, "fees": fees, "slip": slip, "net": gross - fees - slip}


@dataclass
class Plan:
    broker: str
    symbol: str
    currency: str
    entry: float
    stop: float
    target: float
    qty: float = 0.0
    value: float = 0.0
    stop_pct: float = 0.0
    target_pct: float = 0.0
    net_win: float = 0.0
    net_loss: float = 0.0
    fees_round_trip: float = 0.0
    net_rr: float = 0.0
    breakeven_win_rate: float = 100.0
    verdict: str = "SKIP"
    fails: list[str] = field(default_factory=list)
    warns: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        for key in ("qty", "value", "net_win", "net_loss", "fees_round_trip"):
            out[key] = round(out[key], 5 if key == "qty" else 2)
        for key in ("stop_pct", "target_pct", "net_rr", "breakeven_win_rate"):
            out[key] = round(out[key], 2)
        return out


def plan_trade(
    broker: str,
    entry: float,
    stop: float,
    target: float,
    s: Settings,
    symbol: str = "",
    entry_kind: str = "maker",
    locked: bool = False,
    risk_mult: float = 1.0,
) -> Plan:
    """Size a long intraday trade and decide GO / CAUTION / SKIP.

    Size so that the loss at the stop, including fees and slippage, stays within
    account x riskPct (converted to quote currency) and the position never needs
    margin. Target exits are assumed to be limit (maker) orders and stop exits
    market (taker) orders.
    """
    if broker not in BROKERS:
        raise ValueError(f"unknown broker: {broker}")
    ccy = quote_currency(broker, symbol)
    p = Plan(broker=broker, symbol=symbol, currency=ccy, entry=entry, stop=stop, target=target)
    values = (entry, stop, target)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values):
        p.fails.append("Entry, stop and target must be positive numbers.")
        return p
    if not (stop < entry < target):
        p.fails.append("For a long trade the stop must be below entry and the target above.")
        return p
    if broker != "kraken":
        entry_kind = "taker"
    fx = s.audusd if ccy == "USD" else 1.0
    budget = s.account * s.riskPct / 100.0 * fx * max(0.0, min(1.0, risk_mult))
    cash = s.account * fx
    fractional = broker == "kraken"

    def loss_at(q: float) -> float:
        return -scenario(broker, q, entry, stop, entry_kind, "taker", s)["net"]

    lo, hi = 0.0, min(budget / (entry - stop), cash / entry)
    for _ in range(80):
        mid = (lo + hi) / 2
        if loss_at(mid) <= budget:
            lo = mid
        else:
            hi = mid
    qty = math.floor(lo * 1e5) / 1e5 if fractional else float(math.floor(lo))
    win = scenario(broker, qty, entry, target, entry_kind, "maker", s)
    loss = scenario(broker, qty, entry, stop, entry_kind, "taker", s)
    p.qty = qty
    p.value = qty * entry
    p.stop_pct = (entry - stop) / entry * 100
    p.target_pct = (target - entry) / entry * 100
    p.net_win = win["net"]
    p.net_loss = loss["net"]
    p.fees_round_trip = win["fees"]
    p.net_rr = win["net"] / -loss["net"] if loss["net"] < 0 else 0.0
    if win["net"] > 0:
        p.breakeven_win_rate = -loss["net"] / (win["net"] - loss["net"]) * 100

    if qty <= 0:
        p.fails.append("Risk budget too small for this stop after fees.")
    if p.stop_pct > s.maxStopPct:
        p.fails.append(f"Stop is {p.stop_pct:.2f}% away (max {s.maxStopPct}%).")
    if win["net"] <= 0:
        p.fails.append("Target does not cover fees and slippage.")
    elif p.net_rr < 1:
        p.fails.append(f"Net reward:risk {p.net_rr:.2f} is below 1.")
    elif p.net_rr < s.minNetRR:
        p.warns.append(f"Net reward:risk {p.net_rr:.2f} (want {s.minNetRR}+).")
    if win["gross"] > 0 and (win["fees"] + win["slip"]) / win["gross"] > 0.4:
        share = (win["fees"] + win["slip"]) / win["gross"] * 100
        p.warns.append(f"Fees and slippage eat {share:.0f}% of the gross gain.")
    if p.target_pct > 8:
        p.warns.append(f"Target is {p.target_pct:.1f}% away: far for one session.")
    if locked:
        p.fails.append("Circuit breaker is on: no new trades.")
    p.verdict = "SKIP" if p.fails else ("CAUTION" if p.warns else "GO")
    return p
