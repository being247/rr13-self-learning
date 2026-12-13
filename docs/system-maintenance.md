# RR13 routine operating guide

RR13 uses the Windows VPS for MT5, the EA and the market-data bridge. Ubuntu stores the broker candles and backtest records, runs the learner, and serves the authenticated dashboard. Keep live broker trades and historical backtest simulations in their separate dashboard tabs.

## When installing an EA update

1. Stop entries from Telegram and confirm that there are no open RR13 positions you need to manage manually. Existing positions keep their broker-side stop and target, but confirm them in MT5.
2. Copy the compiled `RR13_EA.ex5` into the MT5 data folder's `MQL5/Experts` directory. If MetaEditor is already on the Windows VPS, copy `RR13_EA.mq5` there and compile it in MetaEditor instead.
3. In MT5 Navigator, refresh Expert Advisors or restart MT5. Attach the EA once and set the inputs below. Keep `StartEnabled=false` until the checklist is complete.
4. Allow WebRequest to `https://169-58-149-237.sslip.io` and `https://api.telegram.org` in MT5 Options → Expert Advisors.
5. Start the Windows bridge once, using `py -3.12 .\rr13_mt5_bridge.py --follow-charts --history-years 2`. Do not start a second copy. Confirm its console says it is connected and its active chart list matches the EA's configured symbols.
6. In Telegram, inspect Status and the Dashboard. Confirm Ubuntu score validation is on. Use Start only after the score data is fresh and you intend to permit order placement.

## EA inputs to check

| Input | Value or source |
| --- | --- |
| `SymbolsToTrade` | Comma-separated broker names or unambiguous base symbols, up to eight; for example `BTCUSD,ETHUSD,XAUUSD,USOIL`. The EA resolves a unique broker suffix such as `m`; if multiple matches exist, enter the exact Market Watch symbol. |
| `TF` | The execution timeframe. `PERIOD_CURRENT` uses the attached chart timeframe. The learner stores separate results for each available timeframe. |
| `StartEnabled` | `false` for startup; start manually in Telegram after checking readiness. |
| `UseSMC` / `UseSMCLimit` | `true` / `true` for the intended SMC limit-order setup. |
| `UseLondonBreakout`, `UseTrendPullback`, `UseEMACross`, `UseScalper` | `false` for SMC-only mode. |
| `UseAIGate` | `true`; a fresh valid Ubuntu score may filter a direction. If the score service is unavailable, stale, misconfigured, or returns an invalid response, the EA uses its local SMC and risk checks. |
| `ScoreAPIUrl` | `https://169-58-149-237.sslip.io/api/scores` |
| `ScoreAPIToken` | Copy from the RR13 Telegram dashboard's API keys page. Keep private. |
| `ChartAPIUrl` | `https://169-58-149-237.sslip.io/api/charts/attach` |
| `ChartAPIToken` | Copy from the RR13 Telegram dashboard's API keys page. Keep private. |
| `TgToken` | Your Telegram bot token. Enter locally in MT5; never put it in GitHub. |
| `TgChatID` | Your private Telegram chat ID; `0` lets the bot report the detected chat as configured by this EA. |
| `DashboardURL` | `https://169-58-149-237.sslip.io/performance.html` |

Use conservative `RiskPercent` and `MaxPortfolioRiskPercent` values suitable for a demo account. Check instrument-specific minimum lot, tick value, spread and stop distance. Do not increase risk to compensate for a symbol that has not passed validation.

## Routine checks

### Each day you use the bot

- Confirm MT5 is logged in to the intended account, AutoTrading is enabled, and the EA smile/status is healthy.
- Check the single bridge console for an MT5 connection and the expected symbol list. Successful `POST /api/bars` responses mean candles reached Ubuntu; they do not mean a trade was placed.
- In the private Telegram dashboard, use **Live trades** for broker positions/history and **Backtested Data** for simulated historical holdout trades. Do not combine their counts or P/L.
- Check Status in Telegram for Ubuntu score freshness. When unavailable, the EA may still place locally qualified SMC orders after all local risk and broker checks pass; diagnose connectivity separately.

### Weekly

- On Ubuntu, run `systemctl is-active rr13-feed rr13-chart-worker rr13-site caddy`; all four should report `active`.
- Review `journalctl -u rr13-chart-worker --since '7 days ago' --no-pager` for recent `Training SMC` entries and error lines.
- In **Backtested Data**, check each symbol/timeframe's latest completion time, history span, holdout sample size, win rate, expectancy and readiness label. Older pre-release runs may show summary-only data.
- Confirm no duplicate bridge or Telegram polling process is running. A Telegram HTTP 409 means more than one process is calling `getUpdates` with the same bot token.

### Monthly and before a VPS change

- Make a secure backup of `/opt/rr13/data/rr13_market.db`, the project/site files, and `/etc/rr13/rr13.env`. The environment file contains private tokens and passwords; do not put it in GitHub or an ordinary shared folder.
- Check Windows and Ubuntu disk space. Backtest run logs grow as new runs are stored; keep a secure database backup before any retention cleanup.
- Rotate a token only when needed, then update the matching environment on Ubuntu or local MT5/bridge settings and restart only the affected process.

## What the backtested section records

Every new completed walk-forward run is saved with the broker-bar dataset fingerprint, pair, timeframe, parameter set, 20% chronological holdout metrics, readiness state, and every simulated limit setup. Setup records include fills and outcomes, expiries, price invalidations, replacement cancellations, and orders still open or pending at the holdout boundary. Performance statistics count only filled orders that reached their simulated stop or target. The simulation is not a forward paper account and does not model every live execution cost. The database keeps old runs; source-control backups cover code, not that live database.
