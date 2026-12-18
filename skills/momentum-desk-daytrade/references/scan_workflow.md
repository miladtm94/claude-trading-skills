# Scan Workflow

## Sessions

| Session | Time | Universe |
|---|---|---|
| ASX pre-open | 9:37am Sydney (ASX opens 10:00am, staggered to ~10:10am) | ASX price-sensitive announcements since the prior close (from 7:30am); overnight US close, SPI 200 futures, commodities |
| ASX open / midday | 10:37am / 11:37am Sydney | IBKR ASX screener movers with a catalyst |
| US pre-market | 8:50am New York (12:50am Sydney in AEDT) | US pre-market gappers with news, price > US$5, average volume > 1M shares; ES/NQ futures |
| US open / mid-morning | 9:50am / 10:50am New York | IBKR US screener movers with a catalyst |
| Crypto | 7:47am, 3:47pm, 9:47pm Sydney daily | Kraken USD pairs, top 12 by 24h volume (`crypto_features.py`) |

The full schedule, document ids and phases are in `SKILL.md`.

## Search Plan

Send independent searches in the same turn. Use standard search mode first and extended mode only when results are thin or stale.

1. Market: index futures, VIX, BTC/ETH, AUD/USD, economic calendar for the next six hours.
2. Movers: "premarket gainers news", "ASX announcements price sensitive today", "top gainers ASX today". Before the US open, use a pre-market scanner if `get_screener_capabilities` lists one. Otherwise check whether the screener's change reflects pre-market trading (compare a name's change with its `outside_rth` bars); if it doesn't, find pre-market gappers by web search first and confirm each with an `outside_rth` bar request.
3. For each mover: the primary source (company announcement, exchange filing, Reuters/Bloomberg/AFR/MarketIndex). Fetch the page when the snippet lacks gap, price or volume.
4. Crypto (its own scan): coin-specific catalysts (listing, ETF flows, protocol upgrade, exchange news); funding and fear/greed for context.

Prefer primary sources. A move with no company news is hype or a squeeze: reject it.

## EP Analyzer Field Mapping

`stockbee-episodic-pivot-analyzer` uses record fields before any price lookup, so web-sourced numbers can be passed directly. Leave out any field the sources do not state; never estimate one.

| Event field | Meaning | Typical source |
|---|---|---|
| `symbol`, `event_date` | Ticker, news date (YYYY-MM-DD) | Announcement |
| `catalyst_type` | `guidance_raise`, `fda_approval`, `earnings`, `m_and_a`, `regulatory_approval`, `major_contract`, `major_partnership`, `analyst_upgrade`, `product_launch`, `short_squeeze`, `story_theme` | Classify the news |
| `headline`, `summary` | One line each | Announcement |
| `gap_pct` | Open or pre-market price vs prior close, % | Pre-market quote |
| `day_gain_pct` | Current vs prior close, % | Quote |
| `volume`, `volume_ratio_50` | Volume so far and multiple of the 50-day average | Quote page |
| `close`, `low` | Last price, session low | Quote page |
| `close_location_pct` | Position of last price inside the day range, 0–100 | Compute from high/low/last |
| `risk_pct_to_low` | (last − low) / last × 100 | Compute |
| `dollar_volume`, `market_cap` | Liquidity context | Quote page |
| `prior_20d_return_pct` | Neglect context (a flat or falling stock that gaps is stronger) | Chart page |

The analyzer's liquidity thresholds are US-dollar based; for ASX names convert dollar volume to USD with the current AUD/USD rate before passing it.

## Hard Filters and Grades (enforced by build_scan.py)

- Hard filters (removed entirely): up more than 20%; US price < US$5 or ASX price < A$0.50; momentum below 3; no levels (for example price below VWAP); stop wider than `maxStopPct` (4%); net reward:risk after fees below 1; crypto regime < 40 when measured
- Everything else is graded A (full risk), B (half risk) or C (paper only); see `intraday_rules.md`
- At most three ranked, A before B before C; "no trade" only when no A or B setup is ranked
- Do not reject a name for having already moved past its trigger; `ibkr_features.py` gives it a market or pullback entry instead

## Data Limitations to Report in `notes`

Web search cannot see live VWAP, intraday higher lows or relative volume for most symbols. Say which of these were not verified, how old the newest price is, and which sources failed to load.
