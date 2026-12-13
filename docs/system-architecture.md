# RR13 system architecture

## Target data and execution flow

```mermaid
flowchart LR
  DS[Dukascopy history] -->|provider prices + provenance| Import[History importer]
  Import -->|separate external tables| DB[(RR13 database)]
  MT5[Exness MT5 terminal] --> EA[One RR13 EA scanner · up to 8 symbols]
  EA -->|symbol and timeframe registrations| Feed[Ubuntu authenticated API]
  MT5 --> Bridge[Python MT5 bridge]
  Bridge -->|broker OHLC + instrument specs| Feed
  Feed -->|versioned broker bars| DB
  DB --> Recon[Data quality + discrepancy quarantine]
  DB --> Worker[SMC walk-forward worker]
  Worker -->|scores and research status| Site[Ubuntu website/API]
  Site -->|approved setup configuration| EA
  EA -->|orders through existing MT5 connection| MT5
```

The EA remains the only broker execution route. Dukascopy reference prices are never silently blended with Exness bars. Broker history remains the execution source. Each bar revision receives a content hash and capture timestamp; quality discrepancies are persisted for review.

## Instrument and timeframe rules

The initial configured instruments are BTCUSD, ETHUSD, USOIL, XAUUSD, and EURUSD. Three expansion slots are reserved. A broker symbol suffix is resolved only when there is one unambiguous match. MT5 contract size, tick size/value, volume bounds, and other observed contract properties are stored per broker symbol.

All 21 MT5 periods remain eligible. When data is aggregated from a compatible lower period, the engine records source coverage and omits empty bars. Monthly and weekly bars use UTC calendar bins unless a source-specific session alignment is explicitly configured. Provider instruments that are not contract-identical remain reference-only or quarantined.

## Data stores

The local development backend is SQLite. Tables separate broker bars and revisions, external bars and raw ticks, data quality, discrepancies, chart registrations, versioned SMC events/results, setup records, trades, backtest runs, learning statistics, instrument specifications, and execution records.

The code includes a PostgreSQL connection adapter. Current systemd examples still use SQLite, and no PostgreSQL server migration has been performed or validated. Treat PostgreSQL/TimescaleDB as a production task until setup, migration, restart recovery, and concurrent ingest are exercised on the actual server.

## Current component behavior

| Component | Responsibility |
| --- | --- |
| `RR13_EA.mq5` | Registers up to eight configured broker symbols on one execution timeframe, evaluates SMC setups per symbol, manages portfolio risk and positions, and submits orders through the current MT5 connection. |
| `rr13_mt5_bridge.py` | Reads broker rates and MT5 instrument specs, tracks chart-selected symbols, and streams supported timeframes to the Ubuntu feed. |
| `rr13_feed_server.py` | Authenticates feed writes, validates OHLC/timeframes, versions broker bars, stores outside-provider bars separately, and saves instrument specs. |
| `rr13_data_reconcile.py` | Compares overlapping broker/reference bars and marks differences or missing records as quarantined. It does not merge prices or infer contract equivalence. |
| `rr13_market_intelligence.py` | Aggregates observed bars, reports data quality, identifies confirmed SMC structures, detects a descriptive market regime, and calculates explainable setup scores. |
| `rr13_smc_backtest.py` | Runs chronological walk-forward testing of the existing SMC BOS/order-block limit setup. Broker-feed runs can update the EA score cache; optional Dukascopy runs are isolated research records and never update live scores. This is not yet a test of every SMC pattern in the intelligence module. |
| `rr13_chart_worker.py` | Watches recently registered charts and evaluates each eligible timeframe with enough broker history. |
| `rr13_dukascopy_import.py` | Downloads reference history in monthly chunks and posts source-separated provider data when the authenticated feed is configured. No dataset is shipped with the source tree. |

## Known coverage and safety limits

- Dukascopy BTC/ETH intraday candles have provider limitations; minute candles derived from available tick data contain only observed minutes. Gaps are not filled.
- Dukascopy's LIGHT crude instrument is not automatically equivalent to an Exness USOIL CFD. The configured mapping stays quarantined until contract review.
- Timeframe performance, learning statistics, provider reconciliation, PostgreSQL production mode, and forward-test status must be built from real records. No metrics are seeded or fabricated.
- The present EA has a dedicated SMC main entry route. Its older scalper implementation is not available as an active SMC scalping engine. Do not turn on scalping as part of this branch until the independent SMC module and controls are implemented and tested.
- One EA instance scans up to eight exact broker symbol names on its selected execution timeframe. The worker analyzes all eligible stored periods independently; multi-timeframe research does not mean multi-timeframe execution. Keep one scanner instance on the account to avoid duplicate scanning and overlapping risk.
- The EA has a built-in MT5 high-impact calendar filter. External news/event aggregation, correlation-aware risk, slippage/latency analytics, dashboard START/STOP controls, automatic recovery drills, and full live/demo/history result separation remain outstanding.
- Raw provider ticks are stored with provenance but are not yet used for tick-replay backtests.

## Operational progression

1. Compile the EA and sync the bridge against an MT5 demo terminal.
2. Confirm chart registration, bar timestamps, contract specifications, and database persistence after restart.
3. Import provider data only after feed authentication is configured; inspect source coverage and reconcile overlapping records.
4. Run each asset/timeframe research job and inspect the chronological holdout and data-quality report.
5. Verify the dashboard displays actual persistent status and separate backtest, forward, demo, and live records.
6. Perform demo forward testing and review broker responses and risk accounting.
7. Keep live deployment disabled until explicit authorization and a separate operational review.
