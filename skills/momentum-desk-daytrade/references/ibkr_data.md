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
2. Per candidate (at most 6): `get_price_history` with `step: ONE_DAY`, `step_count: 60`, `outside_rth: false`, and for ASX `exchange: "ASX"`. Save `{"<conid>": <response>, ...}` as `work/daily.json`.
3. Per candidate: `get_price_history` with `step: FIVE_MINS`, `period: ONE_DAY`, `outside_rth: false`. Save as `work/intraday.json`.
4. Write `work/cands.json`: `[{"symbol", "conid", "exchange", "market", "catalyst_type", "headline", "summary", "event_date", "sourceUrl"}]`.
5. Run:
   ```bash
   python3 skills/momentum-desk-daytrade/scripts/ibkr_features.py --session <asx|us> \
     --candidates-json work/cands.json --snapshot-json work/snap.json \
     --daily-json work/daily.json --intraday-json work/intraday.json \
     --audusd <rate> --events-out work/events.json --levels-out work/levels.json
   ```

## What the Script Computes

- `gap_pct` (open vs prior close), `day_gain_pct`, `close_location_pct`, `risk_pct_to_low`, `dollar_volume` in USD, `prior_20d_return_pct`
- `volume_ratio_50`: volume so far ÷ (50-day average × fraction of the session elapsed). Volume is front-loaded after the open, so treat values below 3 as weak.
- Levels: 15-minute opening-range high and low, session VWAP; suggested entry one tick above the opening-range high, stop one tick below VWAP, target +1%, rounded to ASX or US ticks. `build_scan.py` rejects the setup when that stop is more than 0.7% below entry.

## Data Status

`top_status` is `REALTIME`, `DELAYED`, `FROZEN` or `FROZEN_DELAYED`. ASX data is delayed by 20 minutes without an ASX real-time subscription. Delayed data still ranks, but confidence is capped at medium and the scan notes must say levels are delayed.

## Timing

Scans run after the open so the opening range exists: about 10:20am Sydney for the ASX (all groups open by about 10:10am) and 9:50am New York for the US.
