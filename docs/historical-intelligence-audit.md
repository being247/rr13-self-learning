# Historical Intelligence Integration Audit

Audit date: 2026-12-14

## Current verified state

- Production runs on Ubuntu 24.04. `rr13-feed`, `rr13-chart-worker`, `rr13-site`, and Caddy were active at inspection time.
- `https://rr13.online/performance.html` returned HTTP 200. Anonymous `/api/backtests` returned HTTP 401.
- Ubuntu code and GitHub branch `version-4-m15-smc` were at `5c77cc4` during inspection. The local checkout has a pre-existing, uncommitted `performance.html` change; it was preserved.
- The production SQLite database had 1,120,546 broker bars, 203 backtest runs, 53 saved SMC result rows, and 3 dual-strategy snapshots.
- Current broker bar coverage is uneven. Examples: BTCUSDm M15 5,409 bars; XAUUSDm M15 2,193; ETHUSDm no bars. This is not evidence of two years of coverage for each pair.
- Dukascopy acquisition exists in `rr13_dukascopy_import.py`, uses a fixed five-instrument catalogue in `config/instruments.json`, stores external bars/ticks separately, and has no checked-in weekly scheduler or durable resumable job queue.
- Research backtests can use Dukascopy reference bars, but they're labeled separately and don't update live scores. The private backtest API exposes logged setups for new runs; summary-only legacy runs cannot reconstruct them.
- No standalone Telegram dashboard service or authenticated historical-job command implementation was found in this repository. The existing Telegram notifications in the EA are not a historical-job control plane.
- The remote data import process was not running at inspection time. Cached provider files were present; cache presence alone does not establish full validated coverage.

## Safe implementation order

1. Add a durable research-job schema and a separate low-priority systemd worker with bounded CPU/memory/network use. It must never run in the live feed, chart worker, or EA process.
2. Add explicit per-instrument source compatibility and coverage configuration. Discovery must use registered broker symbols, then resolve only exact supported provider instruments; unknown or contract-mismatched instruments stay unsupported rather than being guessed.
3. Make imports restartable and incremental with job state, idempotent upserts, actual coverage reports, and backoff. Keep external prices in source-specific tables.
4. Add an independent weekly timer and status endpoint; provide progress and failure reporting before adding any control actions.
5. Add validation and reconciliation reports, then define an explicit approval policy for research backtests. Do not merge external prices with broker bars.
6. Optimize historical reads and add realistic cost assumptions before comparing strategy performance. Keep higher-timeframe data timestamp-safe and prevent look-ahead.
7. Add authenticated Telegram controls only after command authorization, audit logging, job cancellation, and recovery are in place.
8. Measure resource isolation and live latency on a demo environment before enabling the research worker on production limits.

## Requirements to remove or revise

- Remove the blanket instruction to automatically select the “best” provider. Replace it with a compatibility allowlist and a human-visible source decision for each instrument.
- Revise “automatically repair gaps” to detect and report gaps first. Only fetch a gap when the same source and instrument contract are confirmed; never interpolate missing prices.
- Revise immediate three-month broker-bar deletion. Current learners/backtests may rely on older bars. First migrate/partition and verify retention behavior, then apply a dry-run report and staged deletion with recovery backup.
- Replace “data-quality score” as an unexplained scalar with named checks, coverage, and an explicit status; scores must not imply source equivalence.
- Remove the promise that the VPS alone can guarantee live trading continues when the Windows MT5 terminal or bridge is unavailable. Only the EA and broker terminal can manage live orders; this server can be removed from order approval, but cannot replace MT5 execution.
- Treat 6/12/24 month choices as requested targets, not guaranteed coverage. Some compatible datasets may not exist for all symbols or intervals.
- Do not add parallel backtests or raw tick retention until resource budgets and disk caps are measured; the production DB already occupies about 2.1 GB and the provider cache about 1.2 GB of directory entries.

## Acceptance work still required

No source-discovery, weekly-sync, restart-recovery, retention, Telegram-control, resource-isolation, or live-failure-isolation acceptance tests have been completed. Existing tests cover importer ingestion, source separation, reconciliation primitives, strategy simulation, and auth basics, but do not establish the prompt's full acceptance criteria.

This document is an audit and implementation gate, not a claim that the full master prompt is implemented.
