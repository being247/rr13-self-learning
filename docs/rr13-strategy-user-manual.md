# RR13 Multi-Asset SMC User Manual

## What RR13 is designed to do

RR13 uses one MT5 EA instance to scan up to eight exact broker symbols on a shared execution timeframe. The symbol list is set with the EA's `SymbolsToTrade` input. The Windows bridge follows the active registrations and can stream supported MT5 periods. The Ubuntu worker analyzes registered symbols on periods where enough broker history is available; the EA does not execute on every research timeframe at once.

The EA uses its `TF` input for every listed symbol. If `TF=PERIOD_CURRENT`, it takes the period of the one chart where the EA is attached. Keep one scanner instance only; attaching another instance can duplicate symbol registrations and risk checks. The Python learner assesses other eligible stored periods independently.

The Ubuntu host stores broker bars, runs the research worker and APIs, and serves the website. The Windows host runs the logged-in MetaTrader 5 terminal, RR13 EA, and Python bridge. Broker orders pass through the existing MT5 terminal. Ubuntu's chart-worker, feed, and site services were observed active on 2026-12-13; that does not verify complete history, a broker fill, or profitable results.

## Data sources and their roles

### Exness MT5 broker feed

The bridge requests broker OHLC for active scanner symbols and supported periods. MT5 history availability and the terminal's Max. bars in chart setting determine the actual returned range. The API stores broker candles in the `bars` table and keeps revisions and MT5 contract specifications separately.

### Dukascopy reference history

The importer is designed to request at least two calendar years, where available, and retain source instrument, side, version, and quality metadata. External candles and raw bid/ask ticks use separate database tables from Exness bars. Tick history can be large. Any mismatching or missing overlapping candle is marked for quarantine; the software does not silently synchronize it into the broker series.

BTCUSD and ETHUSD have limited Dukascopy candle coverage at shorter periods; only observed ticks can support derived minute candles where available. Empty minutes remain absent. Dukascopy LIGHT.CMD/USD crude is not assumed to match Exness USOIL. These provider series must stay reference-only or quarantined until instrument equivalence and sessions are reviewed.

After reference bars have been imported, run a separate research backtest with `python rr13_smc_backtest.py --symbol BTCUSD --timeframe M15 --data-source dukascopy` (replace the canonical symbol as needed). These runs appear in the private Backtested Data page, are labeled as reference research, and never update the EA's live score cache. The simulator estimates spread from the provider's ask and bid candle closes; it is not a tick replay or an Exness execution simulation.

## How the SMC research path works

1. **Register symbols.** The EA periodically registers every configured scanner symbol and the shared execution period. The bridge uses active chart registrations to determine which symbols to sync.
2. **Collect broker bars.** The bridge requests available MT5 rates, converts timestamps to epoch UTC, and submits separate timeframe batches. It also reports contract size, tick size/value, and volume limits.
3. **Validate history.** The Python intelligence module checks malformed OHLC, non-finite values, duplicate times, and observed gaps. It never repairs missing candles by filling them.
4. **Identify structures.** Confirmed swings, BOS/CHoCH/MSS, liquidity pools/sweeps, inducement candidates, order blocks, breaker/mitigation blocks, FVGs and their mitigation, displacement, premium/discount, prior day/week levels, and UTC session boundaries are represented as timestamped events. A pivot is dated at the bar where confirmation becomes knowable, avoiding use of future bars as if they were known earlier.
5. **Describe regime and score setup context.** The intelligence module records a descriptive regime and explainable score components. An upward-only adaptive-threshold helper is implemented, but it is not yet connected to the live setup approval path.
6. **Backtest.** The current walk-forward backtester specifically simulates the established BOS/order-block limit-entry setup. It uses chronological training folds and a later holdout, with conservative stop-first handling when a candle touches both stop and target. The private Backtested Data page records every qualifying holdout setup, including fills, expiries, invalidations, replacements, and setups still open or pending at the end. The broader event catalog is not yet wired into every simulated setup type.
7. **Publish status.** The worker may publish fresh readiness/configuration to the existing score API. A result should be considered only when the API, symbol, timeframe, bar timestamp, history quality, holdout counts, and status all match.
8. **Consider an order.** The EA uses only its SMC entry route and the current MT5 connection. The intended target is at least 1:3 reward-to-risk. The EA checks account exposure and broker responses; a request is not called a placed order unless the broker retcode confirms it.

## Position risk and trade management

- Default risk per entry is 1%; terminal controls may select 1–5%.
- Combined open-position and pending-order exposure is capped at 8% of equity by the EA. If any existing exposure cannot be valued because its stop is absent or contract calculation fails, the new entry is blocked.
- Volume is calculated using MT5 `OrderCalcProfit`, the live contract, equity, entry, and stop. If broker minimum volume would exceed available risk, RR13 skips the entry.
- The EA stops opening new entries after 10% equity loss from its stored broker-day starting equity. It cancels its pending RR13 orders and continues managing open stops; it does not force-close positions.
- At +1R, the intended stop management moves risk toward break-even with a spread and configurable cost buffer, without changing the original target. Broker stop-distance and modification response still apply.
- There is no arbitrary daily trade-count limit in the risk policy. Risk and setup filters can still reject a trade.

The EA's daily baseline is persisted as a terminal global variable when first observed that server day. If MT5 and the EA are both offline at the broker's midnight and no baseline was saved, the first observation after restart becomes the baseline; operators should account for this recovery limitation.

## Current deployment status and remaining work

- Ubuntu services are active, but the broker history is not yet two years deep for all recently registered symbols. Verify coverage per symbol and timeframe before relying on validation scores.
- No Dukascopy history is currently stored in the external reference tables. Its importer requires Node.js and authenticated feed access. Provider prices remain separate from Exness prices, and the configured oil provider instrument is not assumed to match Exness USOIL.
- PostgreSQL support has code but has not been tested against a PostgreSQL server or migrated in the Ubuntu systemd deployment. Current services still use SQLite.
- Independent SMC scalping, timeframe performance rankings, dashboard START/STOP/configuration controls, correlation-aware portfolio exposure, and execution-quality analytics are not complete. The EA uses the built-in MT5 high-impact calendar filter; external event sources are not integrated.
- Raw provider ticks are persisted with both quote sides, but the current strategy backtester simulates candle bars and does not replay raw ticks for fill modeling.
- Backtests are simulated historical results. Demo forward results and live results must be kept separate and must not be inferred from backtest metrics.

## Operator setup checklist

1. Install the current EA build in the intended MT5 terminal and compile it in MetaEditor. Keep trading stopped while validating connectivity, history, and scores.
2. Add the Ubuntu HTTPS origin to MT5's WebRequest allowlist. Store feed, score, and chart tokens in local terminal/server environment settings, never in the repository.
3. Start the Python bridge on the Windows terminal host using the correct MT5 terminal path and `--follow-charts`.
4. Verify `/health`, authenticated feed status, selected chart symbols, latest broker bars, and contract-spec rows from the Ubuntu side.
5. Attach one EA instance to a demo chart, configure up to eight exact symbols in `SymbolsToTrade`, choose the shared execution `TF`, and wait for the bridge to synchronize history.
6. Inspect provider import provenance and the reconciliation quarantine before relying on outside data.
7. Run the local suite with `python -m unittest discover -s tests -v`, then inspect per-symbol/timeframe holdout results. The presence of passing tests is not proof that an investment strategy is profitable.
8. Use demo forward testing to validate order placement, retcodes, daily risk reset, break-even edits, restarts, and duplicate prevention before considering live deployment.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No chart appears as selected | Confirm the EA is attached, chart registration token/URL are correct, MT5 WebRequest is allowed, and the Ubuntu API is reachable. |
| No broker candles are stored | Confirm the bridge's terminal path, MT5 login, Market Watch symbol, requested timeframe, chart history availability, feed URL, and token. |
| A period has sparse history | MT5 and the provider may not publish that period. Review row counts and gaps; do not treat aggregated or missing intervals as real candles. |
| External prices are quarantined | Check source instrument, bid/ask side, timestamp/session alignment, contract size, and tick size. Keep independent prices separate until compatibility is established. |
| No trade is placed | Read the EA log for stopped state, closed daily gate, SMC setup invalidation, stale/mismatched approval, spread/session/news gate, portfolio risk, stop distance, or broker rejection. |
| Dashboard performance is empty | Confirm trade snapshots are reaching the site API. Historical simulated results are separate from broker trade history. |
| Telegram reports HTTP 409 | The EA shares one poll lease and update cursor among its chart instances. Stop any other program or old EA instance polling the same Telegram bot token; Telegram permits only one active `getUpdates` poller per token. |
