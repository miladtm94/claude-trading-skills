# Momentum Desk Database Schema

The Momentum Desk app is a Claude artifact with a document database. Collections have odd path segment counts; documents even.

| Path | Written by | Read by |
|---|---|---|
| `settings/main` | App (Rules screen) | Scans, reviews |
| `scans/<YYYY-MM-DD>-<asx\|us>` | Scheduled scans (`build_scan.py` output) | App Scan tab |
| `journal/<id>` | App (Plan → Log trade; Journal → Close) | Reviews |
| `reviews/<YYYY-MM-DD>` | Weekly review (`review_journal.py` output) | App Journal tab |

## settings/main

```json
{"account": 10000, "riskPct": 0.5, "dailyLossPct": 2, "weeklyLossPct": 5, "monthlyLossPct": 8,
 "maxLosses": 2, "revengeMinutes": 30, "audusd": 0.67, "slipPct": 0.05,
 "krakenTier": "t1", "ibkrPlan": "fixed"}
```

## scans/<id>

```json
{
  "scannedAt": "2026-12-01T13:52:31Z",
  "session": "US pre-market + crypto",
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
    "plan": {"verdict": "GO", "net_rr": 1.6, "breakeven_win_rate": 38.5, "stop_pct": 0.5,
             "fees_round_trip": 2.0, "currency": "USD"},
    "rejectReason": null
  }],
  "notes": "data limitations",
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
