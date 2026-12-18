---
name: momentum-desk-daytrade
description: Run an intraday news-momentum scan for an Australia-based trader (ASX via Betashares Direct or IBKR, US via IBKR, crypto via Kraken Pro) and publish it to the Momentum Desk phone app. Combines web-researched catalysts with stockbee-episodic-pivot-analyzer scoring, crypto-regime-analyzer gating, AU fee-aware position sizing, and drawdown-circuit-breaker style rules. Use when the user asks for a momentum scan, day-trade setups, the Momentum Desk scan, a fee check for a 1% target, or a weekly review of the Momentum Desk journal.
---

# Momentum Desk Daytrade

Find the best one to three intraday setups where fresh, company-specific news is driving buying momentum. Each setup gets a structural stop (under VWAP, at most 4% away), a position sized so a stop-out costs the planned risk, half off at 1R and the rest at 2R, and a grade: A (full risk), B (half risk) or C (paper only). Always show the best setups that pass the hard filters; report "no trade" only when nothing passes them or when only C setups remain. This is a research and discipline workflow, not a signal service: never place, modify or cancel orders, never sign in to a broker, and never claim certainty. The trader places every order manually.

## When to Use

- A scheduled or ad-hoc Momentum Desk scan (ASX pre-open/open/midday, US pre-market/open/mid-morning, crypto)
- Checking whether a specific trade clears AU broker fees and the risk rules
- The weekly review of the Momentum Desk trade journal

## Prerequisites

- Python 3.10+; this skill's scripts are standard-library only
- WebSearch / WebFetch for live market context and catalysts
- `stockbee-episodic-pivot-analyzer` (same repo) for catalyst scoring; runs offline from an events JSON
- Optional: `crypto-regime-analyzer` (free CoinGecko/Binance data, no key) when the network allows it
- Optional: `FMP_API_KEY` for OHLCV enrichment in the EP analyzer (US symbols only)
- Recommended: the Interactive Brokers (IBKR) connector for screeners, quotes and price bars. Use only its read-only tools (`get_screener_asset_classes`, `get_screener_capabilities`, `preview_screener`, `search_contracts`, `get_price_snapshot`, `get_price_history`). Never call order, alert, watchlist or saved-screener tools (`create_order_instruction`, `delete_order_instruction`, `create_alert`, `update_alert`, `set_alert_status`, `delete_alert`, `create_watchlist`, `edit_watchlist`, `delete_watchlist`, `create_saved_screener`, `update_saved_screener`, `delete_saved_screener`)
- For publishing: the Momentum Desk artifact database tools (`db_get`, `db_write`, `db_list`) and its slug

## Schedule and phases

Three scheduled tasks, one per market, each firing several times a day. Each run starts with `scripts/session_slot.py --market <asx|us|crypto>`, which reads the clock and the exchange calendar and prints which scan this is (`run`, `session`, `phase`, `docId`, `replay`). Schedules are set in the exchange's own time zone, so daylight saving is handled; Sydney times below are for AEDT (Oct–Apr).

| Task | Schedule | Runs (Sydney, AEDT) | Slots |
|---|---|---|---|
| Stocks – ASX | `CRON_TZ=Australia/Sydney 37 9,10,11 * * 1-5` | 9:37, 10:37, 11:37 | `pre` (watchlist + conditional plans before the 10:00 open), `open` (levels once 20-min-delayed IBKR data holds the 10:00–10:15 opening range), `mid` (recheck + replay of the last US session) |
| Stocks – US | `CRON_TZ=America/New_York 50 8,9,10 * * 1-5` | 12:50, 1:50, 2:50am | `pre` (pre-market gappers, IBKR outside-RTH bars, ES/NQ futures), `open` (opening-range levels on real-time data), `mid` (recheck + replay of the last ASX session) |
| Crypto | `CRON_TZ=Australia/Sydney 47 7,15,21 * * *` | 7:47am, 3:47pm, 9:47pm daily | `am`, `pm`, `eve` (see "Crypto scan") |

Stock scans cover stocks only; crypto has its own task and never rides along. Scan documents are `scans/<exchange date>-<market>-<slot>` (for example `scans/2026-12-18-asx-pre`, `scans/2026-12-17-us-open`, `scans/2026-12-18-crypto-am`); `session_slot.py` prints the id. A separate log-sync task copies recent scans to `logs/momentum-desk/` in the local clone (git-ignored) with `scripts/export_logs.py`.

Each scheduled scan has a time budget: publish within about 15 minutes of starting. `pre` and `open` scans skip Step 0 (the replay), because a late signal is worth less than a missing replay; `mid` scans do the replay.

## Workflow

### Before Step 0: Trading day check

Run `python3 skills/momentum-desk-daytrade/scripts/session_slot.py --market <asx|us|crypto>` (it wraps `market_calendar.py`). If `run` is false (weekend or exchange holiday), send `notify_telegram.py --text "<Session>: market closed today (<reason>)." --silent`, publish nothing, and finish with that one line. Mention `earlyClose` in the notes when true (ASX closes 2:10pm, US 1:00pm).

### Step 0: Replay the previous scan (second scans only)

Replay the most recent scans of the *other* market, whose session has now closed (the ASX midday scan replays last night's US scans; the US mid-morning scan replays today's ASX scans). Fetch `get_price_history` `FIVE_MINS` / `ONE_DAY` for each candidate with levels (use its `conid`; ASX with `exchange: "ASX"`), save `{conid: response}` as `work/replay_bars.json`, run:

```bash
python3 skills/momentum-desk-daytrade/scripts/replay_outcomes.py \
  --scan-json work/prev_scan.json --intraday-json work/replay_bars.json \
  --output work/outcomes.json
```

and write it to `outcomes/<scan id>` with `db_write` (`op: set`). These results are for calibrating the rules over weeks; never change rules after one day.

### Step 1: Load settings and check the circuit breaker

1. Read `settings/main` from the Momentum Desk database; save it as `work/settings.json`. Missing settings fall back to `md_core.Settings` defaults.
2. Read the `journal` collection, save the documents as `work/journal.json`, and run:
   ```bash
   python3 skills/momentum-desk-daytrade/scripts/review_journal.py \
     --journal-json work/journal.json --settings-json work/settings.json --output-dir reports/
   ```
3. If `breaker.state` is `HALTED` or `COOLDOWN`, still write the scan (Step 6) with `noTrade: true` and the breaker reason. Do not research setups the trader cannot take.

### Step 2: Market context

Search for the session's indexes and futures, VIX, BTC/ETH, AUD/USD and scheduled events in the next six hours. Record each figure with its source time. With the IBKR connector, take the futures from IBKR itself (`references/ibkr_data.md`, "Futures and extended hours"): ES and NQ for the US, the SPI 200 future for the ASX, plus last night's US cash close for the ASX pre-open. These trade outside cash hours and set the tone for the open, so they belong in `market.items` with their quote time. If nothing is newer than about 60 minutes, write `noTrade: true` with the reason. Save `work/market.json` as `{"mood": "risk-on|mixed|risk-off", "summary": "...", "items": [{"name","value","change"}]}`. Treat `risk-off` as a reason to rank nothing below `ACTIONABLE_DAY1`.

For crypto, run `crypto-regime-analyzer` when its data sources are reachable and keep its JSON report; otherwise note that the regime was not measured.

### Step 3: Catalyst discovery

When the IBKR connector is available, start from its screener (`references/ibkr_data.md`): today's top percentage gainers with liquidity filters. Then confirm a fresh, company-specific catalyst for each mover by web search. Without IBKR, follow the web search plan in `references/scan_workflow.md`. Aim for five candidates with company-specific news from the last 24 hours, a gap of 3–20%, heavy relative volume and enough liquidity. Record numbers exactly as the sources state them. Reject rumours, social-media hype, penny stocks, names up more than 20% and binary events inside the trading window, with a `rejectReason`.

### Step 4: Score catalysts with the EP analyzer

With IBKR data, save the snapshot and price-history responses as described in `references/ibkr_data.md` and run `ibkr_features.py`; it writes `work/events.json` and `work/levels.json` (opening range, VWAP, pace-adjusted relative volume, suggested entry/stop/target). Always pass `--extended-json` (5-min bars with `outside_rth: true`) for US names: before the open it is the only source of levels, and after the open it adds the pre-market high as a supply level. The phase is chosen from the clock (`--phase auto`): before the cash open the script plans a buy-stop above the pre-market high with the stop under pre-market VWAP, valid only after the open and only within 30 minutes of it; ASX names get a watch plan instead, because the ASX has no pre-market trading. Without IBKR, write `work/events.json` by hand using the field mapping in `references/scan_workflow.md`. Then run:

```bash
python3 skills/stockbee-episodic-pivot-analyzer/scripts/analyze_ep.py \
  --events-json work/events.json --output-dir reports/
```

The EP state sets the best grade a setup can get: `ACTIONABLE_DAY1` → A, `DAY1_WATCH` → B, `DELAYED_EP_WATCH` → B only for a pullback (limit) entry, otherwise C; `CATALYST_WATCH`, `REJECT` or not scored → C. Crypto skips this step.

### Step 5: Plan levels and build the scan

For each surviving candidate set `entryTrigger`, `entry`, `stop` (technical level: one tick under VWAP, at least 0.5% and at most 4% below entry), `target1` (2R), `partial1R`, `orderType` (`buy-stop` below the opening-range high, `market` when holding up to 2% above it, `limit` for a pullback when extended), `invalidIf`, `risk`, `confidence`, `momentum` (1–5) and `broker`. With IBKR data `ibkr_features.py` fills the levels; leave them out of `candidates.json` unless research gives a better level (ASX: "Betashares" when the stock is an ASX ETF or likely on Betashares Direct's list of 550+ shares, otherwise "IBKR"; US: "IBKR"; crypto: "Kraken"). Save `work/candidates.json`, then:

```bash
python3 skills/momentum-desk-daytrade/scripts/build_scan.py \
  --session "<session>" --market-json work/market.json \
  --candidates-json work/candidates.json \
  --ep-report reports/stockbee_episodic_pivot_<timestamp>.json \
  [--crypto-regime-json reports/<crypto-regime-report>.json] \
  --settings-json work/settings.json [--levels-json work/levels.json] \
  --notes "<data limitations>" [--phase preopen] --output work/scan.json
```

In a pre-open scan pass `--phase preopen`: names that fail only for lack of levels go into `watchlist` with their watch plan instead of disappearing.

Every ranked setup also gets an `exitPlan` (chart, hard stop, early exit on a candle close below VWAP or the market gauge, half at 1R with the stop to entry, trailing stop under finished candles, target, time stop); see `references/intraday_rules.md`, "Exit Plan". The script applies the hard filters (up >20%, penny stock, momentum below 3, no levels, stop over `maxStopPct`, net reward:risk after fees below 1, crypto regime below 40), grades the rest A/B/C, sizes each plan for its grade with AU broker fees (`references/broker_fees_au.md`), downgrades to C any B plan whose half size no longer clears fees, ranks at most three (A before B before C), adds the management line, and validates the document. Never hand-edit ranks or grades, and do not add a `rejectReason` for "already moved": the level logic handles that with a market or pullback entry. Change inputs and rerun.

### Step 6: Publish

Write `work/scan.json` to `scans/<YYYY-MM-DD Sydney date>-<suffix>` (suffix from the schedule table) with `db_write` (`op: set`; pass `ifVersion` if the document exists). Then send it to Telegram:

```bash
python3 skills/momentum-desk-daytrade/scripts/notify_telegram.py --scan-json work/scan.json \
  --settings-file work/telegram.txt
```

First save the `settings/telegram` document with `db_get` and `as_file: true` (never without `as_file`, so the token stays out of the transcript) and copy that file to `work/telegram.txt`; Milad enters the bot token and chat id in the app's Rules tab. The script uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from the environment when they are set, otherwise the settings file, flags grade A as GOLDEN, rings for A or B and arrives silently otherwise; when the variables are missing it skips and says so. Never print, echo or log the token. Mention in the notes if Telegram failed. Finish with the notification text, one line per ranked setup and nothing else. The order word follows `orderType`: `buy above` (buy-stop), `buy now near` (market), `limit buy at` (limit). Grade C lines start with `PAPER` instead of `SETUP`:

```
SETUP 1 · SLX (ASX) · grade A · buy above 3.23 · stop 3.09 · half at 3.37 · target 3.51 · net R:R 1.8 · data real-time
SETUP 2 · NWL (US) · grade B half size · buy now near 6.69 · stop 6.47 · half at 6.91 · target 7.13 · net R:R 1.6 · data real-time
PAPER 3 · IRWD (US) · grade C · ...
Open Momentum Desk → Plan before entering. Research only.
```

When there is no A or B setup: `No trade (<session>): <one-line reason>`, followed by the PAPER lines if any. In a pre-open scan add one `WATCH · <symbol> (<market>) · <catalyst> · <watch plan>` line per watchlist name (at most four), and start conditional setups with `SETUP (after the open)`.

### Weekly review

Run `review_journal.py` (Step 1) and write the JSON to `reviews/<YYYY-MM-DD>`. Add `--export-theses work/theses.json` to produce `trader-memory-core` manual-ingest records for deeper postmortems with `signal-postmortem` and `trade-performance-coach`.

## Single-trade check

```bash
python3 skills/momentum-desk-daytrade/scripts/plan_trade.py \
  --broker betashares --symbol BHP --entry 45.20 --stop 44.95 --target 45.66 \
  --account 10000 --risk-pct 0.5
```

## Output

- `scans/<date>-<session>` document (schema: `references/momentum_desk_schema.md`)
- `outcomes/<scan id>` replay of the previous scan (`replay_outcomes.py`)
- `reports/momentum_desk_review_<date>.json` and `.md`
- `reports/stockbee_episodic_pivot_<timestamp>.json` from Step 4

## Crypto scan

Crypto runs as its own scheduled task (never inside a stock scan), every day, against Kraken's liquid USD pairs (the AUD pairs are thin; Kraken Pro AU trades the USD pairs).

1. `session_slot.py --market crypto` gives the slot and document id.
2. Step 1 (settings, journal, breaker) as for stocks.
3. Regime: run `crypto-regime-analyzer` (needs `api.coingecko.com` and `fapi.binance.com` allowed). If it can't run, say so; every crypto setup is then capped at grade B.
4. Features and levels: `python3 skills/momentum-desk-daytrade/scripts/crypto_features.py --levels-out work/levels.json --candidates-out work/candidates.json` (needs `api.kraken.com`). It ranks the universe by 24h volume, reads 1-hour bars and finds two long setups:
   - **24h-high breakout**: up at least 3% in 24h, above the 24h VWAP, within 2% of the 24h high, volume at least 1.2x normal. Buy-stop above the 24h high, stop under the 24h VWAP.
   - **Dip reversal** (counter-trend): at least 10% below the 7-day high, 1h RSI at or below 30 in the last 12 hours, then a 1h close above the prior 1h high with RSI turning up. Buy-stop above the latest 1h high, stop under the 12-hour low. A dip that hasn't turned gets a `watchPlan` only.
5. Research only the coins with a setup or watch plan: coin-specific news (listings, ETF flows, unlocks, hacks, exchange news), funding and fear/greed. Fill `catalyst` and `sourceUrl`, lower `momentum` when the move is market-wide with no coin news, and drop a coin with negative news (hack, unlock, delisting).
6. `build_scan.py --session "<session>" --market-json work/market.json --candidates-json work/candidates.json --levels-json work/levels.json [--crypto-regime-json <report>] --output work/scan.json`, then publish to the slot's `docId` and send Telegram as in Step 6. Watch-only dips go in the notes.

## Resources

- `references/scan_workflow.md` — search plan, EP field mapping, rejection rules
- `references/intraday_rules.md` — the trading rules and how they map to this repo's discipline skills
- `references/broker_fees_au.md` — Betashares, IBKR and Kraken fee models with sources and check dates
- `references/momentum_desk_schema.md` — database paths and document schemas
- `references/ibkr_data.md` — IBKR connector calls, file layout for `ibkr_features.py`, futures and extended hours, data-status rules
- `scripts/market_calendar.py` — ASX and US trading days, holidays and early closes
- `scripts/notify_telegram.py` — Telegram delivery (setup in `references/telegram_setup.md`)
- `scripts/session_slot.py` — which scan a scheduled run is (slot, phase, document id, replay)
- `scripts/crypto_features.py` — Kraken 1h features, breakout and dip-reversal levels
- `scripts/export_logs.py` — writes scans to `logs/momentum-desk/` for the local log sync
