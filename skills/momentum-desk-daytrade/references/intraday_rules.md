# Intraday Rules

These rules adapt this repository's swing-trading discipline skills to a one-hour news-momentum trade. They are enforced in two places: the scan builder (before a setup is published) and the Momentum Desk phone app (before a trade can be logged).

| Rule | Momentum Desk default | Repo counterpart |
|---|---|---|
| Risk per trade | 0.5% of account, net of fees and slippage | `position-sizer` fixed fractional |
| Max stop distance | 0.7% of entry | Tighter than EP-day-low stops in `stockbee-episodic-pivot-analyzer` |
| Target | About +1%, limit order | — |
| Net reward:risk | ≥ 1.5 GO, 1–1.5 CAUTION, < 1 SKIP | `breakout-trade-planner` R-multiple checks |
| Time stop | Exit after 60 minutes if the target has not hit | — |
| Daily loss | 2% of account → halted until tomorrow | `drawdown-circuit-breaker` `max_daily_loss` (2%) |
| Losses per day | 2 → halted until tomorrow | — |
| Losing streak | 2 in a row → 24-hour cooldown | `drawdown-circuit-breaker` `losing_streak_cooldown` |
| Weekly drawdown | 5% → halted until Monday | `drawdown-circuit-breaker` `weekly_drawdown_halt` |
| Monthly drawdown | 8% → halted until the 1st | `drawdown-circuit-breaker` `monthly_drawdown_halt` |
| Revenge window | 30 minutes after a losing exit | `pre-trade-discipline-gate` revenge window (24h for swing) |
| Checklist | Fresh news, trigger fired, market not selling off, not chasing, stop placed | `pre-trade-discipline-gate` planned-entry checks |
| No overnight holds | Close by session end | — |

Dates use Australia/Sydney. Break-even trades count as wins, as in `trader-memory-core`.

## Why These Numbers

- A 1% target leaves little room for costs. At Kraken Pro tier 1 the maker round trip alone is 0.80%, so crypto rarely passes.
- A stop of 0.7% or less with a 1% target needs a win rate of roughly 40–45% after costs to break even; review whether the journal achieves that after 30 trades.
- The 30-trade minimum before judging an edge follows `weekly-performance-digest` and `trade-performance-coach` practice.
