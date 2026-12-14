# RR13 dual-strategy architecture

## Current staged implementation

RR13 is being extended in place. The A+ layer and Main SMC layer are independent research engines; they do not call one another to create their underlying signals.

### A+ Strategy

`rr13_dual_strategy.py` evaluates the confirmed event catalog from `rr13_market_intelligence.analyze_smc` for each supplied timeframe. It records Liquidity Sweep, CHoCH, FVG, and BOS separately, for bullish and bearish directions. Each component is counted once at most for a direction and timeframe. The configured grade is `A+[1/4]` through `A+[4/4]`; the default minimum grade is three, while lower grades remain visible as monitored opportunities.

### Main SMC Strategy

The Python SMC event analyzer runs separately. Its event catalog includes confirmed swing points, BOS/CHoCH, order blocks and breaker transitions, fair value gaps and mitigations, liquidity sweeps, equal highs/lows, higher/lower highs/lows, trendline sweeps, supply/demand zone annotations, dealing range, and previous day/week levels. Supply/demand annotations currently arise from the order-block detector; they are not an independently calibrated zone model. The live EA still uses its pre-existing SMC entry logic.

### Agreement and duplicate handling

Each timeframe receives its own agreement classification: bullish agreement, bearish agreement, conflict, independent A+, independent SMC, or no signal. The snapshot also gives confirmed events stable identities and groups identical opportunities across timeframes so the same event is not counted as multiple independent confirmations. An independent opportunity is preserved when the other engine has no signal.

Agreement adds no quality uplift by default. It can only be marked supported when a frozen OOS validation record has at least 100 observations, a positive combined-minus-best-individual expectancy delta, and a positive lower 95% confidence bound. This release does not yet generate those records; therefore its agreement uplift remains off.

### Persistence and private dashboard

`rr13_chart_worker.py` checks registered symbols across all MT5 timeframes, reads up to `RR13_DUAL_ANALYSIS_BARS` (default 2,000) recent closed broker bars per timeframe, and writes an immutable snapshot when the observed bar set changes. Snapshots include strategy version and timeframe coverage. `GET /api/dual-strategy` requires the same dashboard session as the private performance page. The public website does not receive this data.

The dashboard's **Dual Strategy Intelligence** view is monitoring-only. It shows per-symbol/timeframe bias, A+ grade, component confirmations, Main SMC structure, agreement classification, and symbol/timeframe filters. It neither approves a broker order nor writes a live score.

## Existing live execution and safety boundary

The EA already has one portfolio-aware sizing function, shared stop/target checks, risk accounting over open positions and pending orders, signal claims for duplicate SMC submissions, and broker-retcode validation. Ubuntu is a research/data service; the existing EA remains the live SMC execution path. A+ has not been connected to the EA, so it cannot place trades in this staged release. No change in this analytics layer turns live trading on or changes the current SMC score gate.

Before A+ can use the shared EA execution path, it needs a local MQL5 signal implementation and must pass compiler, Strategy Tester, demo-account, and order-attribution checks. The shared EA risk manager must remain the final authority. Conflicting signals need a configurable policy; independent entries should remain observable and should not be silently discarded.

## Validation and cost-model work still required

The present SMC backtester separates chronological folds and a final holdout, uses broker spread where available, and logs simulated limit setup states for new runs. It does not yet run the complete dual matrix: A+ alone, SMC alone, agreements, conflicts, and independent opportunities. It also does not yet model each account's commissions, swaps, fill delay, and slippage together. Until those values are provided from the broker or account and included in a frozen OOS procedure, results are gross/descriptive and cannot justify a live quality uplift.

The next backtest release should:

1. Freeze training, validation, and final OOS date ranges by instrument/timeframe.
2. Build signals using only data available at each signal timestamp.
3. Run the five strategy cohorts separately and preserve every simulated setup, including unfilled/cancelled/expired cases.
4. Apply source-specific bid/ask, commission, swap, delay, and slippage assumptions; identify missing costs and keep the live gate closed when costs are unknown.
5. Compare agreement with the best individual strategy using paired, time-aware uncertainty intervals and sufficient OOS samples.
6. Store strategy/version attribution on each result and show these comparisons in the private dashboard.

## Historical data sources

The current Ubuntu importer uses the pinned `dukascopy-node@1.52.0` client for public Dukascopy historical exports. It stores provider candles and ticks in source-separated tables and does not merge them into Exness broker bars. The project currently treats those values as reference research until each instrument's contract, session, and quote construction has been reconciled. BTC/ETH tick files are large and must be downloaded with the configured gentle monthly batches.

References: [Dukascopy historical-data export](https://www.dukascopy.com/swiss/english/marketwatch/historical/), [dukascopy-node documentation](https://www.dukascopy-node.app/), [tick-data download guidance](https://www.dukascopy-node.app/downloading-tick-data), and [MetaTrader 5 real-tick testing features](https://www.metatrader5.com/en/terminal/help/algotrading/testing_features).
