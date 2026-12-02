# Intraday Rules

These rules adapt this repository's swing-trading discipline skills to an intraday news-momentum trade (rules version 2, 3 Dec 2026). They are enforced in two places: the scan builder (before a setup is published) and the Momentum Desk phone app (before a trade can be logged).

| Rule | Momentum Desk default | Repo counterpart |
|---|---|---|
| Risk per trade | `riskPct` of account, net of fees and slippage; grade A full, B half, C paper only | `position-sizer` fixed fractional |
| Stop | One tick under VWAP, at least 0.5% and at most 4% (`maxStopPct`) below entry; a wider stop means a smaller position, not a skip | EP-day-low stops in `stockbee-episodic-pivot-analyzer` |
| Entry | Buy-stop above the 15-min opening-range high; buy now if holding up to 2% above it; limit on a pullback if further extended | — |
| Targets | Half off at 1R (stop to entry), the rest at 2R (`targetR`) or on a 5-min close below VWAP | `breakout-trade-planner` R-multiple targets |
| Net reward:risk | ≥ 1.5 GO, 1–1.5 CAUTION (grade B at most), < 1 SKIP | `breakout-trade-planner` R-multiple checks |
| Time stop | Exit if 1R has not come within 90 minutes; out 15 minutes before the close | — |
| Daily loss | 2% of account → halted until tomorrow | `drawdown-circuit-breaker` `max_daily_loss` (2%) |
| Losses per day | 2 → halted until tomorrow | — |
| Losing streak | 2 in a row → 24-hour cooldown | `drawdown-circuit-breaker` `losing_streak_cooldown` |
| Weekly drawdown | 5% → halted until Monday | `drawdown-circuit-breaker` `weekly_drawdown_halt` |
| Monthly drawdown | 8% → halted until the 1st | `drawdown-circuit-breaker` `monthly_drawdown_halt` |
| Revenge window | 30 minutes after a losing exit | `pre-trade-discipline-gate` revenge window (24h for swing) |
| Checklist | Fresh news, trigger fired, market not selling off, not chasing, stop placed | `pre-trade-discipline-gate` planned-entry checks |
| No overnight holds | Close by session end | — |

Dates use Australia/Sydney. Break-even trades count as wins, as in `trader-memory-core`.

## Grades

| Grade | Size | Needs |
|---|---|---|
| A | Full risk | EP `ACTIONABLE_DAY1`, momentum ≥ 4, plan GO, real-time data, market not risk-off |
| B | Half risk | One of: EP `DAY1_WATCH` (or `DELAYED_EP_WATCH` with a pullback entry), momentum 3, plan CAUTION, delayed data, risk-off market |
| C | Paper only | EP `REJECT`/`CATALYST_WATCH`/not scored, or a B plan whose half size no longer clears fees |

## Why These Numbers

- Version 1 (stop ≤ 0.7%, target +1%) produced "no trade" on every scan from 30 Nov to 3 Dec 2026: every actionable name had a structural stop of 1.6–3.3%. Stocks moving 10%+ on news swing 1–2% inside one 5-minute bar, so a 0.7% stop sits inside the noise.
- Fixed minimum commissions dominate small accounts. With about A$10 at risk per trade (about US$6.70), IBKR fixed pricing (US$1 minimum per order) takes roughly 30% of the risk budget, so most US plans net about 1:1. IBKR tiered pricing or Betashares Direct ($0 ASX brokerage) fixes most of that.
- Judge the rules on the replayed outcomes and the journal after 30+ trades, not after one day.
