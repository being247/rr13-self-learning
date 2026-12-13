# RR13 deployment and system flow

RR13 uses two VPS hosts. Ubuntu hosts the website, APIs, market database and SMC learning worker. Windows hosts the logged-in MT5 terminal, EA and Python bridge. All strategy research and execution in this deployment uses M15. The EA is the only component that sends broker orders.

## Data flow

```mermaid
flowchart LR
  Broker <--> MT5[Windows MT5]
  MT5 --> EA[RR13 EA: SMC limit orders]
  MT5 --> Bridge[Windows Python bridge]
  EA -->|attached chart heartbeat| Site[Ubuntu website and APIs]
  Bridge -->|closed M15 bars| Feed[Ubuntu market feed]
  Feed --> DB[(SQLite on Ubuntu)]
  Site --> DB
  DB --> Worker[Ubuntu chart learner]
  Worker -->|validated SMC parameters| DB
  EA -->|M15 score/config request| Site
  Bridge -->|trade snapshots| Site
  Browser -->|dashboard and performance| Site
```

## Ubuntu services

| Service | Purpose |
| --- | --- |
| `rr13-feed.service` | Authenticated bar ingestion at `/api/bars`; active chart selection at `/api/selection`. |
| `rr13-site.service` | Static site, login, score/trade APIs, and chart registration endpoints. |
| `rr13-chart-worker.service` | Watches recent EA chart registrations, runs `rr13_smc_backtest.py` once 1,000 M15 bars are available, and publishes approved configuration. |
| Caddy | HTTPS reverse proxy to the above local services. |

All persistent market and app data is in `/opt/rr13/data/rr13_market.db`. Secrets are in `/etc/rr13/rr13.env` with restricted permissions. The RR13 site is `https://169-58-149-237.sslip.io`; the existing Stella Bebe route on port 80 is separate and remains untouched.

## Chart-specific history and learning

1. Attach the RR13 EA to the MT5 symbol you want to learn. The EA registers that symbol with `POST /api/charts/attach` and sends a heartbeat every 30 seconds. On detach it sends a detach request.
2. Run the Windows bridge with `--follow-charts`. It reads the authenticated active-chart list, requests up to five years by default (adjustable with `--history-years`), and streams new bars. It does not enumerate all broker pairs.
3. MT5's **Max bars in chart** option and the broker determine how much history its API can return. Set it high enough to expose the history you want; 200,000 bars can hold roughly five years of M15 data for a continuously traded instrument. Restart MT5 and leave the terminal connected.
4. Ubuntu starts the walk-forward SMC analysis after at least 1,000 M15 bars arrive, using all available history. It selects parameters from three chronological training folds, then evaluates a later chronological 20% holdout. A direction is approved only with at least 30 holdout trades in that direction, win rate strictly above 60%, and positive mean R. If no training configuration qualifies, the report shows a default-configuration holdout descriptively but keeps both directions blocked. Short samples can be analyzed but may not meet the readiness checks.
5. When approved, the EA reads the M15 SMC configuration and applies it to SMC limit entries. Other strategy toggles are disabled in chart-learning mode. Strategy Tester bypasses the remote approval gate; use its own historical test controls.

The MT5 Strategy Tester bypasses the remote Ubuntu approval gate; tester results do not demonstrate that the live gate passed. The 60% threshold is a rule for this system, not a forecast or guarantee. Historical data can be incomplete, spreads/commissions/slippage may differ from the simulation, and repeated retraining means the holdout is not permanently untouched. Do not infer future profitability from a pass. Validate on demo before enabling real orders.

## Windows setup

1. Keep the broker account logged into MT5. Under **Tools → Options → Charts**, set **Max bars in chart** as high as the history you want MT5 to expose (200,000 supports roughly five years of M15); restart MT5 and allow history to load. Confirm the symbol in Market Watch and attach the EA to its chart.
2. Compile the updated `RR13_EA.mq5` in MetaEditor. Keep `TF=PERIOD_M15` and `AIBaseTF=PERIOD_M15`. Add `https://169-58-149-237.sslip.io` to MT5 **Tools → Options → Expert Advisors → Allow WebRequest for listed URL**.
3. Set the EA's `ChartAPIToken` and `ScoreAPIToken` using the Ubuntu secret values. Keep the tokens private. Leave `StartEnabled=false` until setup is verified on a demo account.
4. Install the bridge requirements with the Python version installed alongside MT5. Set `RR13_FEED_URL=https://169-58-149-237.sslip.io/api/bars`, `RR13_FEED_TOKEN` and the score/trade endpoint settings as needed. Run `py -3.12 .\rr13_mt5_bridge.py --follow-charts` from the folder containing the bridge.
5. Leave MT5 and the bridge running. Check Ubuntu `journalctl -u rr13-chart-worker -f` for coverage/training progress and `/api/status` for ingest. No strategy becomes ready until the full history and validation conditions pass.

Use this Windows PowerShell command to start the live bar bridge after setting its token in the same PowerShell session:

```powershell
$env:RR13_FEED_URL = 'https://169-58-149-237.sslip.io/api/bars'
$env:RR13_FEED_TOKEN = '<feed token from Ubuntu>'
py -3.12 .\rr13_mt5_bridge.py --follow-charts
```

## Recovery and operations

- Ubuntu keeps the historical database and results; back up `/opt/rr13/data` and `/etc/rr13` securely.
- A bridge restart is safe for bar ingestion because bars are upserted by symbol, timeframe and timestamp. It needs MT5 running and will fetch history again for active chart symbols.
- If the score/API is unavailable or stale, the live EA's approval gate should block a new setup. Open positions remain managed by the EA/MT5.
- Verify services with `systemctl status rr13-feed rr13-site rr13-chart-worker --no-pager`; inspect worker logs with `journalctl -u rr13-chart-worker -n 100 --no-pager`.
- Do not copy secrets into Git, docs, screenshots, public logs or chat.
