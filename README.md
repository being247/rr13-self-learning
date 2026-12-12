# RR13 three-part deployment

This branch contains the RR13 strategy research/scoring code, Windows MT5 bridge and EA, Ubuntu feed/worker services, and Vercel dashboard API. The system is split by runtime:

- Windows VPS: MT5, `RR13_EA.mq5`, and `rr13_mt5_bridge.py`.
- Ubuntu VPS: authenticated market-feed receiver, persistent SQLite candle history, model training, and live scoring.
- Vercel: static site plus login, private score/trade APIs, and private Blob storage.

The EA remains the only order executor. See the [strategy manual](docs/rr13-strategy-user-manual.md) and [system architecture and setup guide](docs/system-architecture.md) before starting services.

## Data and security

The market history is stored in `/opt/rr13/data/rr13_market.db` on Ubuntu. Models and selected-pair artifacts also stay on Ubuntu. The Windows bridge starts by backfilling all broker Forex pairs, then follows Ubuntu's authenticated pair-selection endpoint to narrow continuous sync to the top 20 selected pairs. Vercel Blob stores score snapshots and trade snapshots; it does not store candle history. The browser receives data through an authenticated dashboard session. Secrets belong in host environment files and Vercel project variables, never source control.

`version-2` remains a separate branch. Changes on this branch do not modify the copy running on the Windows VPS.

