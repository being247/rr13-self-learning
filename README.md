# RR13 Multi-Asset SMC Intelligence Engine

RR13 is a multi-symbol SMC research and execution system. One MT5 EA instance scans a configurable list of up to eight exact broker symbols on one execution timeframe. The Windows MT5 bridge streams broker bars to the Ubuntu APIs; the Ubuntu learner assesses available registered symbol/timeframe history.

## Current implementation status

- The EA accepts up to eight exact broker symbols using `SymbolsToTrade`; all use the selected `TF`. The canonical instrument map supports provider-data comparisons and broker specifications.
- The MT5 bridge and API accept all 21 MT5 periods. Broker bars and external reference prices are stored separately.
- The EA uses its configured timeframe (or the attached chart period when `TF=PERIOD_CURRENT`), routes entries through SMC limit orders, caps requested portfolio risk at 8%, and checks broker retcodes before reporting an order as placed.
- Python modules identify confirmed SMC structures and regime/quality metrics, and provide chronological walk-forward SMC limit-order backtesting.
- A separate A+ analyzer grades Liquidity Sweep, CHoCH, FVG, and BOS once each per direction/timeframe; the Main SMC analyzer remains independent. The agreement layer records agreement/conflict/independent signals and never applies an agreement uplift without a frozen, sufficiently sampled OOS validation record.
- The Ubuntu chart worker persists versioned dual-strategy snapshots for the timeframes with broker bars. The private performance dashboard reads them from session-protected `GET /api/dual-strategy`; this monitoring layer does not place trades or change the EA score cache.
- Dukascopy import and broker/external discrepancy quarantine tools are present. **No historical provider dataset has been imported into the Ubuntu database in this workspace.** BTC/ETH M1-M30 provider coverage and the Exness oil contract mapping require particular care; see `config/instruments.json`.
- SQLite remains the local default. A PostgreSQL adapter and schema are present, but PostgreSQL operation has not been exercised against a running PostgreSQL server. Ubuntu deployment still uses the existing SQLite service configuration until that migration is verified.
- Ubuntu chart-worker, feed, and site services were verified active on 2026-12-13. The broker-history set is incomplete for some registered symbols; verify each symbol/timeframe coverage and score readiness before allowing entries. EA compilation does not establish live broker execution, backtest profitability, or demo-forward readiness.
- The private Telegram dashboard has **Live trades**, **Backtested Data**, and **Dual Strategy Intelligence** tabs. New snapshots are immutable and retain the strategy version and bar timestamps. Older backtest summaries are flagged as incomplete where the original per-setup log was not recorded.
- Windows VPS input values and daily/weekly/monthly operating checks are documented in [`docs/system-maintenance.md`](docs/system-maintenance.md).

## Local development

Use Python 3.12 and create the ignored virtual environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

SQLite data defaults to `data/rr13_market.db`; set `RR13_MARKET_DB` to choose another file. Production PostgreSQL is selected with `RR13_DATABASE_URL`, but validate the adapter and schema against the intended PostgreSQL version before switching services.

## External history import

The importer needs Node.js 20+, `dukascopy-node` as pinned in `package.json`, and authenticated access to the Ubuntu market-feed endpoint. It requests at least two calendar years, keeps provider candles in `rr13_external_bars`, and stores raw bid/ask ticks in `rr13_external_ticks`; it never inserts external prices into Exness `bars`. Tick archives can be large; use `--skip-ticks` only if you deliberately want candle history without raw ticks.

```powershell
$env:RR13_FEED_URL = 'https://<ubuntu-host>/api/bars'
$env:RR13_FEED_TOKEN = '<feed-token>'
.\.venv\Scripts\python.exe .\rr13_dukascopy_import.py --years 2
```

To compare provider bid bars with broker bars and quarantine mismatches:

```powershell
.\.venv\Scripts\python.exe .\rr13_data_reconcile.py --symbol EURUSD --timeframe M15
```

Cross-reference results are not a price merge. Contract/session compatibility must be checked before any reference dataset is used to approve execution.

## Windows MT5

Compile `RR13_EA.mq5` in MetaEditor, add the website origin to MT5's WebRequest allowlist, and configure local tokens in the terminal. Attach the EA to one chart, set up to eight exact broker names in `SymbolsToTrade`, and choose the shared execution timeframe. On the Windows terminal host, run the bridge with `--follow-charts --history-years 2` to request a two-year backfill across supported periods. MT5 history availability and its Max. bars in chart setting limit what the bridge can retrieve. Do not paste tokens into source control or chat.

## Important limits

The existing live EA remains the SMC-only execution path. A+ is monitoring-only until an independently validated backtest, cost model, MQL5 integration, compiler verification, and demo forward test are complete. The dual-strategy backtest matrix (A+ only, SMC only, agreement, conflict, and independent opportunities) and agreement performance comparison are still to be implemented. Current Python SMC holdout results do not yet model all account-specific commission, swap, and slippage costs; they must not be presented as net live performance. There are no fabricated performance results. A backtest report is not evidence of a profitable strategy.
