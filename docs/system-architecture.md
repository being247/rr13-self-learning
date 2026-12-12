# RR13 system architecture and synchronization

This is a three-host system with explicit ownership. MT5 on Windows is the only component that sends or manages broker orders. Python on Ubuntu learns and scores from market bars. Vercel hosts the website and authenticated APIs that carry scores and trade history between hosts.

## Components and responsibilities

| Component | Runs where | Owns | Sends/receives |
| --- | --- | --- | --- |
| RR13 EA + MT5 terminal | Windows VPS | Signals, risk checks, order execution, position management | Reads remote AI scores; writes orders to broker |
| `rr13_mt5_bridge.py` | Windows VPS | MT5 data export | Closed OHLC bars to Ubuntu; deal and position snapshots to Vercel |
| `rr13_feed_server.py` | Ubuntu VPS | Authenticated market data receiver | Persists bars in SQLite for the learner |
| `rr13_learn.py` | Ubuntu VPS | Historical analysis, pair ranking, training, live scoring | Reads SQLite; writes model artifacts locally and publishes scores to Vercel |
| Vercel site + Functions | Vercel | Website, login, score API, trade API | Stores private score and trade records in Vercel Blob |
| Dashboard browser | User device | Presentation only | Authenticated reads from Vercel; refreshes every 15 seconds |

The Windows MT5 bridge is necessary because the Python `MetaTrader5` package attaches to a Windows terminal. Ubuntu cannot use that terminal API directly. The bridge sends historical and incremental closed candles over HTTPS; the EA stays on Windows and remains the sole trade executor.

## Data flow

```mermaid
flowchart LR
  Broker[Broker] <--> MT5[Windows MT5 terminal]
  MT5 --> EA[RR13 EA: strategies and execution]
  MT5 --> Bridge[Windows Python bridge]
  Bridge -->|Bearer token, closed OHLC bars| Feed[Ubuntu FastAPI receiver]
  Feed -->|Bearer token, selected pair list after ranking| Bridge
  Feed -->|upsert by symbol, timeframe, UTC| DB[(SQLite market cache)]
  DB --> Learner[Ubuntu RR13 learner and scorer]
  Learner -->|Bearer token, score protocol RR13AI1| ScoreAPI[Vercel score API]
  ScoreAPI --> Blob[(Private Vercel Blob)]
  EA -->|authenticated GET by symbol and timeframe| ScoreAPI
  Bridge -->|magic-filtered trade snapshots| TradeAPI[Vercel trade API]
  TradeAPI --> Blob
  Browser[Dashboard login] -->|session cookie, poll every 15s| TradeAPI
```

## Data contracts

### Closed market candles: Windows to Ubuntu

The bridge posts batches to `POST /api/bars` as JSON:

```json
{"symbol":"EURUSDm","timeframe":"M15","bars":[{"time":1735689600,"open":1.04,"high":1.05,"low":1.03,"close":1.045}]}
```

`time` is the MT5 Unix UTC open time for a **closed** candle. The receiver validates symbol, timeframe, and OHLC, then upserts into `data/rr13_market.db`, keyed by `(symbol,timeframe,time)`. Only closed candles are sent. Ubuntu needs a persistent disk because SQLite is the historical bar store.

### AI score: Ubuntu to Vercel to EA

Python posts one latest score per selected symbol and model timeframe to `POST /api/scores`:

```json
{"version":"RR13AI1","symbol":"EURUSDm","base_tf":"M15","generated_utc":1735689900,"bar_utc":1735689600,"p_long":0.61,"p_short":0.18,"thr_long":0.55,"thr_short":0.58}
```

The API stores the current score at a private Vercel Blob key and returns the score to the EA on authenticated `GET /api/scores?symbol=EURUSDm&base_tf=M15`. Probability fields are returned as strings because the existing EA JSON reader expects strings. The EA checks schema, symbol, timeframe, and score freshness. A failed request or stale/malformed score closes the optional AI gate. Add the Vercel domain to MT5's **Tools → Options → Expert Advisors → Allow WebRequest for listed URL** list. Set `ScoreAPIUrl` to the full `/api/scores` URL and `ScoreAPIToken` to the score token in EA inputs; never commit the token.

The model trained with `--base M15` scores M15 bars. It still uses the other configured timeframes as aligned features, but the EA gate itself is one score per EA chart symbol and `AIBaseTF`.

### Trade log: Windows to Vercel to browser

The bridge reads MT5 deal history and current positions for `MagicNumber` (default `130013`). It groups deals by position ID, maps the EA comment (`smc`, `lb`, `tpb`, `ema`, `scalp`) to the strategy card, and posts changed open/closed snapshots to `POST /api/trades`. The API overwrites the same private Blob record as a position changes from open to closed. Realized P/L includes the recorded deal profit, swap, and commission. This log is limited to trades carrying the configured EA magic number.

The dashboard at `/performance.html` requires its password, reads an HttpOnly session cookie, and refreshes the paginated trade feed every 15 seconds. A browser cannot see MT5 directly; the Windows bridge must be running for updates to arrive. Vercel Blob is the shared private record store, not a relational database.

## Deployment configuration

### Ubuntu VPS

1. Use Ubuntu with a persistent disk and a dedicated `rr13` account. Copy the project files there and create a Python virtual environment.
2. Install `requirements.txt`; the Ubuntu worker uses SQLite and does **not** install/import the Windows-only MetaTrader5 package for `--source sqlite`.
3. Configure `/etc/rr13/rr13.env` with `RR13_FEED_TOKEN`, `RR13_SCORE_API_URL=https://<your-vercel-domain>/api/scores`, and `RR13_SCORE_TOKEN`. Use long random secrets; keep the file readable only by root and the `rr13` service account.
4. Configure Caddy (or another TLS reverse proxy) to proxy the VPS IP or feed hostname to `127.0.0.1:8787`. The feed service binds localhost; do not expose the Uvicorn port directly. For a raw IP, use Caddy's internal CA and configure the Windows bridge with the exported root certificate via `--feed-ca`. Set `RR13_FEED_URL=https://<Ubuntu-public-IP>/api/bars` and the same feed token on Windows.
5. Enable `rr13-feed.service` first. After Windows has backfilled the initial bars and `/api/status` reports data, enable `rr13-worker.service`. SQLite lives at `/opt/rr13/data/rr13_market.db`; model files and pair-selection files live under `/opt/rr13`.

The worker screens available cached symbols and retains up to 20 that pass the configured out-of-sample criteria. The Windows bridge must first backfill the candidate symbols/timeframes. Starting the Ubuntu worker before bars arrive will fail/skip training; start the worker after the initial backfill or restart it after the cache is populated. If refreshing the pair selection, stop the worker, run a fresh training screen, then restart it.

### Windows VPS

1. Keep MT5 logged into the intended account and enable Algo Trading only when ready. The EA magic number and bridge `--magic` must match (default `130013`).
2. Install the bridge requirements on Windows (`MetaTrader5` must match that terminal installation). Set `RR13_FEED_URL`, `RR13_FEED_TOKEN`, `RR13_TRADES_URL=https://<your-vercel-domain>/api/trades`, and `RR13_TRADE_TOKEN` as protected environment variables or use a local secrets file outside the repository.
3. For initial all-pair screening, start with `py -3.12 rr13_mt5_bridge.py --all-forex --follow-selection`. This transfers broker Forex history for all seven timeframes (up to 30,000 closed bars each), then polls Ubuntu's protected `/api/selection` endpoint every five minutes and automatically narrows ongoing candle sync to the selected list after training. Initial transfer size and time depend on broker symbol count and MT5 history availability.
4. Keep the bridge alive under a Windows service/task supervisor and monitor its log. It needs to remain connected to the same logged-in MT5 terminal as the EA.

### Vercel

Deploy the `site` branch as the RR13 site project. Enable Vercel Blob with **private** access and set project environment variables for `RR13_SCORE_TOKEN`, `RR13_TRADE_TOKEN`, `DASHBOARD_PASSWORD`, and `SESSION_SECRET`. The Blob integration supplies its own storage credential. Generate unique tokens; the Ubuntu score token must match Vercel's score token, and the Windows trade token must match Vercel's trade token. The dashboard password is what the user enters at `/performance.html`; keep it distinct from API tokens. Redeploy after adding environment values.

The static site and Functions run on Vercel. The long-running learner and MT5 bridge do not: keep them on their VPS hosts. If Blob storage or its usage limit is unavailable, API writes fail and trade/score ingestion stops; the EA fails closed on unavailable scores when the AI gate is enabled.

## Safe startup order

1. Create Vercel Blob and set the four Vercel environment variables. Deploy the `site` branch and note the site domain.
2. Configure the Ubuntu feed receiver, TLS proxy, feed token, DB path, score API URL, and score token. Confirm `/health` is reachable over HTTPS. For a raw-IP Caddy certificate, copy Caddy's public root certificate to Windows and pass its file path as `--feed-ca` (or `RR13_FEED_CA`).
3. Configure Windows environment variables, then run the MT5 bridge with `--all-forex` to backfill bars and begin the live feed. Confirm Ubuntu `/api/status` reports symbols and bars.
4. Start or restart Ubuntu training/scoring after the data cache exists. Confirm new scores are published and fresh.
5. In MT5, add the Vercel site domain to the WebRequest allowlist. Enter score URL/token and set `AIBaseTF=PERIOD_M15`. Confirm fresh score reads in the Experts log before turning on the AI gate.
6. Enter the dashboard password at `/performance.html`. Confirm trades appear after bridge sync. This page reports actual broker deal outcomes, not merely EA signals.
7. Only then enable automated trading, after reviewing risk settings and validating on demo. A bridge/API outage stops score refresh; with the AI gate enabled, new setups that require a score are blocked.

## Operational boundaries and recovery

- Ubuntu `rr13_market.db` is the historical candle source; back it up with the model and `rr13_pair_selection.json` artifacts.
- Vercel Blob stores the latest score per symbol/timeframe and the dashboard trade snapshots. It does not store the candle history.
- Python model artifacts and the SQLite market cache stay on Ubuntu, not in GitHub or Vercel.
- The EA continues its strategy/risk/order logic on Windows if Ubuntu is down; the optional AI gate blocks new entries when its remote score is unavailable/stale. Position management remains within MT5/EA.
- The bridge's in-memory cursors reset on restart. It will backfill history again (idempotent SQLite upserts) and resend trade snapshots; Vercel records use stable paths so duplicate uploads update the same record.
- Each host's secret values must be configured independently. Never paste actual tokens into Git, website source, screenshots, or public logs.
- The repo's `version-2` running version is unchanged. Version 3 changes are isolated to the version branch until manually installed and enabled on the VPS.

