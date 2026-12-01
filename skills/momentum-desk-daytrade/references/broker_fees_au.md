# AU Broker Fee Models

Checked 30 November 2026 from each broker's public pricing page. Brokers change fees; confirm against your own account and update `md_core.py` and the app's Rules screen if they differ.

| Venue | Market | Per side | Notes |
|---|---|---|---|
| Betashares Direct | ASX ETFs and 550+ ASX shares | A$0 brokerage | ASX only; custodial; check the stock is on Betashares' list |
| IBKR | ASX | 0.08% of value, minimum A$6 | Fixed and tier I rates are the same |
| IBKR | US stocks (fixed) | US$0.005 per share, minimum US$1, maximum 1% of value | Fixed pricing includes exchange fees |
| IBKR | US stocks (tiered) | US$0.0035 per share, minimum US$0.35 | Exchange, clearing and regulatory fees are extra |
| IBKR | AUD→USD conversion | About 0.2 bps, minimum US$2 per conversion | One-off when funding; not per trade |
| Kraken Pro AU | Crypto spot | Tier 1 0.40% maker / 0.80% taker; tier 2 0.30/0.60; tier 3 0.22/0.38; tier 4 0.20/0.35 | Tier by 30-day volume or assets on platform |

## Venue Suitability for Intraday Trading

- Betashares Direct is built for long-term investing and applies a Fair Use Policy against excessive or unreasonable trading activity. Do not route intraday setups there; scans assign ASX setups to IBKR.
- None of Betashares Direct, CMC Invest or moomoo AU offers a data API that the cloud scans can use for ASX prices; IBKR is the data source.

## Modelling Choices

- Entries on Kraken can be limit (maker) or market (taker); target exits are modelled as limit (maker); stop exits as market (taker).
- Stock entries and exits are modelled at the broker's single rate.
- Slippage and spread default to 0.05% per side and are added to both scenarios.
- Position size is solved so the loss at the stop, including fees and slippage, stays inside the risk budget; positions never use margin.

## Sources

- https://www.betashares.com.au/direct/pricing
- https://www.interactivebrokers.com.au/en/pricing/commissions-home.php
- https://www.kraken.com/au/pro/fees
