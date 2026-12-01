---
layout: default
title: "Momentum Desk Daytrade"
grand_parent: English
parent: Skill Guides
nav_order: 44
lang_peer: /ja/skills/momentum-desk-daytrade/
permalink: /en/skills/momentum-desk-daytrade/
generated: true
---

# Momentum Desk Daytrade
{: .no_toc }

Run an intraday news-momentum scan for an Australia-based trader (ASX via Betashares Direct or IBKR, US via IBKR, crypto via Kraken Pro) and publish it to the Momentum Desk phone app. Combines web-researched catalysts with stockbee-episodic-pivot-analyzer scoring, crypto-regime-analyzer gating, AU fee-aware position sizing, and drawdown-circuit-breaker style rules. Use when the user asks for a momentum scan, day-trade setups, the Momentum Desk scan, a fee check for a 1% target, or a weekly review of the Momentum Desk journal.
{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/momentum-desk-daytrade){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

# Momentum Desk Daytrade

---

## 2. When to Use

- A scheduled or ad-hoc Momentum Desk scan (ASX open, US pre-market, crypto)
- Checking whether a specific trade clears AU broker fees and the risk rules
- The weekly review of the Momentum Desk trade journal

---

## 3. Prerequisites

- Python 3.10+; this skill's scripts are standard-library only
- WebSearch / WebFetch for live market context and catalysts
- `stockbee-episodic-pivot-analyzer` (same repo) for catalyst scoring; runs offline from an events JSON
- Optional: `crypto-regime-analyzer` (free CoinGecko/Binance data, no key) when the network allows it
- Optional: `FMP_API_KEY` for OHLCV enrichment in the EP analyzer (US symbols only)
- For publishing: the Momentum Desk artifact database tools (`db_get`, `db_write`, `db_list`) and its slug

---

## 4. Quick Start

```bash
python3 skills/momentum-desk-daytrade/scripts/review_journal.py \
     --journal-json work/journal.json --settings-json work/settings.json --output-dir reports/
```

---

## 5. Workflow

### Step 1: Load settings and check the circuit breaker

1. Read `settings/main` from the Momentum Desk database; save it as `work/settings.json`. Missing settings fall back to `md_core.Settings` defaults.
2. Read the `journal` collection, save the documents as `work/journal.json`, and run:
   ```bash
   python3 skills/momentum-desk-daytrade/scripts/review_journal.py \
     --journal-json work/journal.json --settings-json work/settings.json --output-dir reports/
   ```
3. If `breaker.state` is `HALTED` or `COOLDOWN`, still write the scan (Step 6) with `noTrade: true` and the breaker reason. Do not research setups the trader cannot take.

### Step 2: Market context

Search for the session's indexes and futures, VIX, BTC/ETH, AUD/USD and scheduled events in the next six hours. Record each figure with its source time. If nothing is newer than about 60 minutes, write `noTrade: true` with the reason. Save `work/market.json` as `{"mood": "risk-on|mixed|risk-off", "summary": "...", "items": [{"name","value","change"}]}`. Treat `risk-off` as a reason to rank nothing below `ACTIONABLE_DAY1`.

For crypto, run `crypto-regime-analyzer` when its data sources are reachable and keep its JSON report; otherwise note that the regime was not measured.

### Step 3: Catalyst discovery

Follow `references/scan_workflow.md`. Aim for five candidates with company-specific news from the last 24 hours, a gap of 3–20%, heavy relative volume and enough liquidity. Record numbers exactly as the sources state them. Reject rumours, social-media hype, penny stocks, names up more than 20% and binary events inside the trading window, with a `rejectReason`.

### Step 4: Score catalysts with the EP analyzer

Write the stock candidates to `work/events.json` using the field mapping in `references/scan_workflow.md`, then run:

```bash
python3 skills/stockbee-episodic-pivot-analyzer/scripts/analyze_ep.py \
  --events-json work/events.json --output-dir reports/
```

Only `ACTIONABLE_DAY1` and `DAY1_WATCH` may be ranked. `DELAYED_EP_WATCH` means do not chase Day 1. Crypto skips this step.

### Step 5: Plan levels and build the scan

For each surviving candidate set `entryTrigger`, `entry`, `stop` (technical level, at most 0.7% below entry), `target1` (about +1%), `invalidIf`, `risk`, `confidence`, `momentum` (1–5) and `broker`. Save `work/candidates.json`, then:

```bash
python3 skills/momentum-desk-daytrade/scripts/build_scan.py \
  --session "<session>" --market-json work/market.json \
  --candidates-json work/candidates.json \
  --ep-report reports/stockbee_episodic_pivot_<timestamp>.json \
  [--crypto-regime-json reports/<crypto-regime-report>.json] \
  --settings-json work/settings.json --notes "<data limitations>" \
  --output work/scan.json
```

The script applies the hard filters, sizes every plan with AU broker fees (`references/broker_fees_au.md`), rejects anything whose net reward:risk after fees is below 1, ranks at most three, and validates the document. Never hand-edit ranks; change inputs and rerun.

### Step 6: Publish

Write `work/scan.json` to `scans/<YYYY-MM-DD Sydney date>-<asx|us>` with `db_write` (`op: set`; pass `ifVersion` if the document exists). Finish with a two-to-three-line summary: ranked symbols with trigger, stop and target, or "No trade" with the reason, and "Details in Momentum Desk".

### Weekly review

Run `review_journal.py` (Step 1) and write the JSON to `reviews/<YYYY-MM-DD>`. Add `--export-theses work/theses.json` to produce `trader-memory-core` manual-ingest records for deeper postmortems with `signal-postmortem` and `trade-performance-coach`.

---

## 6. Resources

**References:**

- `skills/momentum-desk-daytrade/references/broker_fees_au.md`
- `skills/momentum-desk-daytrade/references/intraday_rules.md`
- `skills/momentum-desk-daytrade/references/momentum_desk_schema.md`
- `skills/momentum-desk-daytrade/references/scan_workflow.md`

**Scripts:**

- `skills/momentum-desk-daytrade/scripts/build_scan.py`
- `skills/momentum-desk-daytrade/scripts/md_core.py`
- `skills/momentum-desk-daytrade/scripts/plan_trade.py`
- `skills/momentum-desk-daytrade/scripts/review_journal.py`
