# IBKR Connector Data

The Interactive Brokers connector gives real-time or delayed market data depending on the account's market data subscriptions. Use read-only tools only; never create, change or delete orders, alerts, watchlists or saved screeners.

## Discovery: screener

Call `get_screener_capabilities` once per selector, then `preview_screener`:

| Session | selector | locations | scanner | filters |
|---|---|---|---|---|
| ASX | `STOCK.HK` | `["STK.HK.ASX"]` | `SCAN_changePerc_DESC` | `usdPriceAbove` 0.35, `avgUsdVolumeAbove` 1000000, `changePercAbove` 3 |
| US | `STK` | `["STK.US.MAJOR"]` | `SCAN_changePerc_DESC` | `priceAbove` 5, `avgVolumeAbove` 1000000, `changePercAbove` 3 |

Use `max_results` 15. Results carry `contract_id` and the ticker in `contract_description`. Add any web-found movers with `search_contracts` (pick the row whose `exchange` matches the market).

## Prices

1. One batch `get_price_snapshot` call: `contract_id_exs` = `["<conid>@ASX", ...]` (use `@SMART` for US), `market_data_names` = `["last", "prior_close", "open", "high", "low", "volume", "change", "top_status"]` (8 fields → at most 12 contracts per call). Save the response as `work/snap.json`.
2. Per candidate (at most 6): `get_price_history` with `step: ONE_DAY`, `step_count: 53`, `outside_rth: false`, and for ASX `exchange: "ASX"`. Save `{"<conid>": {"time", "close", "volume"}, ...}` as `work/daily.json` (only those three arrays are needed).
3. Per candidate: `get_price_history` with `step: FIVE_MINS`, `period: ONE_DAY`, `outside_rth: false`. Save as `work/intraday.json`. Skip this in a pre-open scan (there are no regular-hours bars yet).
3b. Per US candidate: `get_price_history` with `step: FIVE_MINS`, `period: ONE_DAY`, `outside_rth: true`. Save as `work/extended.json`. These bars carry IBKR's after-hours, overnight and pre-market trades; the script uses the bars from 4:00am ET for the pre-market high, low, VWAP and volume.
4. Write `work/cands.json`: `[{"symbol", "conid", "exchange", "market", "catalyst_type", "headline", "summary", "event_date", "sourceUrl"}]`.
5. Run:
   ```bash
   python3 skills/momentum-desk-daytrade/scripts/ibkr_features.py --session <asx|us> \
     --candidates-json work/cands.json --snapshot-json work/snap.json \
     --daily-json work/daily.json --intraday-json work/intraday.json \
     --extended-json work/extended.json \
     --audusd <rate> --events-out work/events.json --levels-out work/levels.json
   ```

## Futures and Extended Hours

Futures trade almost around the clock and lead the cash open. Use `search_futures` (allowed read-only tool) and `get_price_snapshot` with `["last", "prior_close", "change", "top_status"]`:

| Market | Future | `search_futures` symbol | Exchange |
|---|---|---|---|
| US | E-mini S&P 500 | `ES` | CME |
| US | E-mini Nasdaq-100 | `NQ` | CME |
| ASX | SPI 200 | `AP` | SNFE |

Take the front month (nearest expiry with volume). Put each in `market.items` as `{"name": "ES fut", "value": "<last>", "change": "<change %>"}` with the quote time in the notes. If a future can't be found or is delayed, say so and use a web source. For the ASX pre-open also record last night's S&P 500 and Nasdaq closes, and gold, oil and iron ore when a material ASX name depends on them.

US single stocks: `get_price_snapshot` before the open returns the latest extended-hours trade as `last` for most names; `ibkr_features.py` prefers the newest `outside_rth` bar when it exists.

## What the Script Computes

- `gap_pct` (open vs prior close), `day_gain_pct`, `close_location_pct`, `risk_pct_to_low`, `dollar_volume` in USD, `prior_20d_return_pct`
- `volume_ratio_50`: volume so far ÷ (50-day average × fraction of the session elapsed). Volume is front-loaded after the open, so treat values below 3 as weak.
- Pre-open (US): pre-market high/low/VWAP/volume (`pmHigh`, `pmVwap`, `pmVolPctOfAvg` = pre-market volume as % of the 50-day average daily volume; above about 10% is heavy). Entry is a buy-stop one tick above the pre-market high, valid only after the open (skip the first five minutes) and cancelled if it opens below pre-market VWAP or has not triggered within 30 minutes; stop one tick under pre-market VWAP. Names fading below pre-market VWAP get a watch plan only.
- Pre-open (ASX): no levels; a watch plan for the 15-min opening-range breakout.
- Levels (open): 15-minute opening-range high and low, session VWAP. Entry is a buy-stop one tick above the opening-range high; when price already holds up to 2% above it, buy now at the last price; further above, a limit on a pullback to the OR high or just above VWAP. Stop one tick below VWAP and at least 0.5% below entry; `partial1R` and `target1` (2R, `--target-r`) are rounded to ASX or US ticks. `build_scan.py` rejects stops wider than `maxStopPct` (4%).

## Data Status

`top_status` is `REALTIME`, `DELAYED`, `FROZEN` or `FROZEN_DELAYED`. ASX data is delayed by 20 minutes without an ASX real-time subscription. Delayed data still ranks, but confidence is capped at medium and the scan notes must say levels are delayed.

## Timing

See the schedule in `SKILL.md`. Pre-open scans (9:37am Sydney, 8:50am New York) deliver a plan before the bell. The ASX open scan runs at 10:37am Sydney because ASX data from IBKR is delayed 20 minutes without an ASX real-time subscription: at 10:37 the delayed bars cover the full 10:00–10:15 opening range (at 10:20 they often held only the first bar). With an ASX real-time subscription it could run at about 10:20am. The US open scan runs at 9:50am New York on real-time data.
