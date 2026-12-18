# Momentum Desk Database Schema

The Momentum Desk app is a Claude artifact with a document database. Collections have odd path segment counts; documents even.

| Path | Written by | Read by |
|---|---|---|
| `settings/main` | App (Rules screen) | Scans, reviews |
| `scans/<exchange date>-<asx\|us>-<pre\|open\|mid>`, `scans/<Sydney date>-crypto-<am\|pm\|eve>` | Scheduled scans (`build_scan.py` output; ids from `session_slot.py`); `phase` is `preopen` or `open`, and pre-open scans carry a `watchlist`. Older scans used `-asx`, `-asx2`, `-us`, `-us2` | App Scan tab |
| `journal/<id>` | App (Plan → Log trade; Journal → Close) | Reviews |
| `reviews/<YYYY-MM-DD>` | Weekly review (`review_journal.py` output) | App Journal tab |
| `outcomes/<scan id>` | Next scan (`replay_outcomes.py` output) | App Scan tab (past scans) |

## settings/main

```json
{"account": 10000, "riskPct": 0.5, "dailyLossPct": 2, "weeklyLossPct": 5, "monthlyLossPct": 8,
 "maxLosses": 2, "revengeMinutes": 30, "audusd": 0.67, "slipPct": 0.05,
 "krakenTier": "t1", "ibkrPlan": "fixed", "maxStopPct": 4, "targetR": 2}
```

## scans/<id>

```json
{
  "scannedAt": "2026-12-01T13:52:31Z",
  "session": "US pre-market",
  "market": {"mood": "mixed", "summary": "...", "items": [{"name": "S&P 500 fut", "value": "6,850", "change": "+0.4%"}]},
  "fx": {"AUDUSD": 0.67},
  "noTrade": false,
  "noTradeReason": null,
  "candidates": [{
    "rank": 1, "symbol": "ABC", "name": "ABC Corp", "market": "US", "broker": "IBKR",
    "catalyst": "one line", "sourceUrl": "https://...", "priceAtScan": 10.0, "changePct": 7.5,
    "relVol": 5.0, "momentum": 4, "setup": "opening-range breakout",
    "entryTrigger": "break above pre-market high 10.00 on rising volume",
    "entry": 10.0, "stop": 9.95, "target1": 10.1, "timeStopMin": 60,
    "invalidIf": "loses VWAP", "risk": "...", "confidence": "medium",
    "epState": "ACTIONABLE_DAY1", "epType": "GUIDANCE_EP", "epScore": 91.25,
    "grade": "A", "sizeLabel": "full size", "gradeNotes": [], "orderType": "buy-stop",
    "partial1R": 10.05, "conid": "123", "management": "Sell half at 10.05 (1R) ...",
    "plan": {"verdict": "GO", "net_rr": 1.6, "breakeven_win_rate": 38.5, "stop_pct": 0.5,
             "target_pct": 1.0, "fees_round_trip": 2.0, "currency": "USD",
             "qty": 132, "value": 1320.0, "net_win": 10.1, "net_loss": -6.7},
    "rejectReason": null
  }],
  "notes": "data limitations",
  "rules": {"maxStopPct": 4.0, "targetR": 2.0, "riskPct": 0.5, "gradeRisk": {"A": 1.0, "B": 0.5, "C": 0.5}},
  "pipeline": {"skill": "momentum-desk-daytrade", "epAnalyzer": true, "cryptoRegime": 55.0}
}
```

## journal/<id>

```json
{"id": "t...", "date": "2026-12-01", "symbol": "ABC", "broker": "ibkr-us", "ccy": "USD",
 "qty": 132, "entry": 50, "stop": 49.8, "target": 50.5, "estFees": 8.6, "fx": 0.67,
 "exit": 50.5, "fees": 2.0, "followed": true, "note": "",
 "createdAt": "2026-12-01T14:35:00Z", "closedAt": "2026-12-01T15:10:00Z"}
```

`exit: null` means the trade is open. P&L in AUD is `((exit − entry) × qty − fees) / fx`.

## reviews/<date>

The JSON written by `review_journal.py`: `overall`, `last7Days`, `byBroker`, `byHour`, `breaker` (`state`, `reasons`, `until`), `insights`.

## outcomes/<scan id>

The JSON written by `replay_outcomes.py`: `scanId`, `session`, `scannedAt`, `replayedAt`, `candidates` (`symbol`, `grade`, `rank`, `result` = `TARGET` | `STOP` | `PARTIAL_THEN_STOP` | `CLOSED_AT_END` | `NO_FILL` | `NO_DATA`, `r`, `fillPrice`, `fillTime`, `exitTime`, `maxFavR`, `maxAdvR`), `byGrade` (`trades`, `wins`, `totalR`). R is before fees.
