# RR13 two VPS setup (fixed M15)

RR13 is split across two machines. The Windows VPS runs MetaTrader 5, the EA, and the Python bridge. Ubuntu stores history, trains and validates the SMC setup, hosts the APIs, and serves the website. The EA is the only order executor. The bridge follows only symbols with an attached RR13 EA chart; no all-pairs scan is used.

Read the [strategy manual](docs/rr13-strategy-user-manual.md) and [deployment guide](docs/system-architecture.md) before enabling live orders.

## Learning and execution

- The learning and execution timeframe is fixed to M15. The EA sends chart attach heartbeats for its symbol; Ubuntu analyzes it after a 1,000-bar warm-up, using however much valid history is available.
- `rr13_mt5_bridge.py --follow-charts` reads the authenticated active-chart list, requests up to five years by default, and streams updates. Change the request with `--history-years`; MT5's **Max bars in chart** and broker availability determine how many bars are actually returned.
- `rr13_smc_backtest.py` selects SMC limit-order parameters from the available history using chronological training folds and evaluates a later holdout. If no candidate qualifies, it reports the default setup descriptively but keeps the live gate closed. Short samples may fail the out-of-sample trade-count, win-rate and expectancy checks; the 60% target is a gate, never a promise.
- `rr13_chart_worker.py` monitors attached charts and retrains/republishes their SMC configuration. An unready score keeps that direction blocked.

## Storage and hosting

Market bars, SMC results, score records, and trade history use SQLite at `/opt/rr13/data/rr13_market.db` on Ubuntu. Ubuntu also serves the website and private APIs over HTTPS at `https://169-58-149-237.sslip.io`. The existing Stella Bebe site remains on its separate port 80 route. Keep tokens in `/etc/rr13/rr13.env` on Ubuntu and local EA/bridge settings on Windows; never commit them.

The Ubuntu chart learner is `rr13-chart-worker.service`; market ingestion is `rr13-feed.service`; site/API is `rr13-site.service`. Windows requires the logged-in MT5 terminal to remain open, the bridge to run with `--follow-charts`, and the EA attached to each symbol you want to learn. See the deployment guide for exact startup steps.
