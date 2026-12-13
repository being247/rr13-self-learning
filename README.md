# RR13 Multi-Asset SMC Intelligence Engine

RR13 is being extended from the earlier M15 chart workflow toward the supplied multi-asset, all-timeframe SMC execution brief. Work remains on the existing `version-4-m15-smc` branch.

## Current implementation status

- Supports the five initial canonical assets in `config/instruments.json` and reserves three expansion slots. Broker suffix matching refuses ambiguous matches.
- The MT5 bridge and API accept all 21 MT5 periods. Broker bars and external reference prices are stored separately.
- The EA now selects the attached chart timeframe, routes entries through its SMC path only, uses limit orders, caps requested portfolio risk at 8%, and checks broker retcodes before reporting an order as placed.
- Python modules identify confirmed SMC structures and regime/quality metrics, and provide chronological walk-forward SMC limit-order backtesting.
- Dukascopy import and broker/external discrepancy quarantine tools are present. **No historical provider dataset has been imported into the Ubuntu database in this workspace.** BTC/ETH M1-M30 provider coverage and the Exness oil contract mapping require particular care; see `config/instruments.json`.
- SQLite remains the local default. A PostgreSQL adapter and schema are present, but PostgreSQL operation has not been exercised against a running PostgreSQL server. Ubuntu deployment still uses the existing SQLite service configuration until that migration is verified.
- EA compilation and local Python tests pass; this does not establish live broker execution, backtest profitability, or demo-forward readiness. Keep live trading stopped.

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

Compile `RR13_EA.mq5` in MetaEditor, add the website origin to MT5's WebRequest allowlist, and configure local tokens in the terminal. On the Windows terminal host, run the bridge with `--follow-charts`; the active chart registrations choose symbols while the bridge syncs eligible timeframes. Do not paste tokens into source control or chat.

## Important limits

The requested production system still needs full SMC event-to-setup learning integration, independent SMC scalping controls, dashboard controls/status, correlation/news/execution-quality safeguards, provider coverage validation, PostgreSQL deployment verification, and demo forward testing. There are no fabricated performance results. A backtest report is not evidence of a profitable strategy.
