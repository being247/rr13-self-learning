#!/usr/bin/env python3
"""Run one SMC history/backtest pipeline per recently attached EA chart."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from rr13_db import connect, ensure_schema
from rr13_market_intelligence import TIMEFRAME_MINUTES

DB = os.environ.get("RR13_MARKET_DB", "/opt/rr13/data/rr13_market.db")
SITE = os.environ.get("RR13_SITE_API", "https://169-58-149-237.sslip.io")
PYTHON = sys.executable
TRAIN_SCRIPT = Path(__file__).with_name("rr13_smc_backtest.py")
RETRAIN_SECONDS = int(os.environ.get("RR13_RETRAIN_SECONDS", "21600"))
POLL_SECONDS = int(os.environ.get("RR13_CHART_POLL_SECONDS", "30"))
TIMEFRAMES = tuple(TIMEFRAME_MINUTES)


def minimum_bars(timeframe):
    configured = os.environ.get("RR13_MIN_BARS_" + timeframe)
    if configured:
        return max(20, int(configured))
    minutes = TIMEFRAME_MINUTES[timeframe]
    if timeframe == "MN1":
        return 24
    if timeframe == "W1":
        return 80
    if timeframe == "D1":
        return 250
    if minutes is not None and minutes <= 30:
        return 1000
    return 400


def active_charts():
    now = int(time.time())
    with connect(DB) as db:
        ensure_schema(db)
        try:
            rows = db.execute("SELECT DISTINCT symbol FROM rr13_chart_registrations WHERE detached=0 AND last_seen>=?", (now - 180,)).fetchall()
        except sqlite3.OperationalError:
            return []
    return sorted({str(row[0]) for row in rows if row[0]})


def bars_status(symbol, timeframe):
    with connect(DB) as db:
        row = db.execute("SELECT MIN(time),MAX(time),COUNT(*) FROM bars WHERE symbol=? AND timeframe=?", (symbol, timeframe)).fetchone()
    return row if row and row[0] is not None else None


def saved_result(symbol, timeframe):
    with connect(DB) as db:
        try:
            row = db.execute("SELECT metrics,trained_utc FROM rr13_smc_results_v2 WHERE symbol=? AND timeframe=?", (symbol, timeframe)).fetchone()
        except sqlite3.OperationalError:
            return None
    if not row:
        return None
    try:
        return json.loads(row[0]), int(row[1])
    except (ValueError, TypeError):
        return None


def publish_cached(symbol, metrics, current_bar):
    token = os.environ.get("RR13_SCORE_TOKEN", "")
    if not token:
        print("Score publishing paused: RR13_SCORE_TOKEN is missing.", flush=True)
        return
    cfg = metrics.get("config", {})
    ready_long = bool(metrics.get("ready_long", False))
    ready_short = bool(metrics.get("ready_short", False))
    oos = metrics.get("oos", {})
    payload = {
        "version": "RR13AI1", "symbol": symbol, "base_tf": metrics.get("base_tf", "M15"),
        "generated_utc": str(int(time.time())), "bar_utc": str(int(current_bar)),
        "p_long": 1 if ready_long else 0, "p_short": 1 if ready_short else 0,
        "thr_long": 0.6 if ready_long else 0, "thr_short": 0.6 if ready_short else 0,
        "smc_ready": bool(metrics.get("ready", False)),
        "smc_swing_len": int(cfg.get("swing_len", 3)),
        "smc_lookback": int(cfg.get("lookback", 120)),
        "smc_ob_max_age_bars": int(cfg.get("age", 30)),
        "smc_sl_buffer_atr": float(cfg.get("buffer", 0.2)),
        "smc_max_sl_atr": float(cfg.get("max_sl", 3.0)),
        "smc_win_rate": float(oos.get("win_rate", 0)),
        "smc_trades": int(oos.get("trades", 0)),
    }
    req = urllib.request.Request(SITE + "/api/scores", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as response:
        if response.status not in (200, 202):
            raise RuntimeError(f"score API returned HTTP {response.status}")


def main():
    print(f"RR13 chart learner started; {len(TIMEFRAMES)} timeframes enabled.", flush=True)
    while True:
        try:
            charts = active_charts()
            now = int(time.time())
            for symbol in charts:
                for timeframe in TIMEFRAMES:
                    status = bars_status(symbol, timeframe)
                    if not status:
                        continue
                    first, latest, count = int(status[0]), int(status[1]), int(status[2])
                    years = (latest - first) / (365.25 * 86400)
                    min_bars = minimum_bars(timeframe)
                    if count < min_bars:
                        continue
                    result = saved_result(symbol, timeframe)
                    stale = result is None or now - result[1] >= RETRAIN_SECONDS
                    if stale:
                        print(f"Training SMC for {symbol} {timeframe}: {count} available bars, {years:.2f} years.", flush=True)
                        proc = subprocess.run([PYTHON, str(TRAIN_SCRIPT), "--symbol", symbol, "--timeframe", timeframe,
                                               "--db-path", DB, "--win-target", "60"],
                                              cwd=str(TRAIN_SCRIPT.parent), check=False)
                        if proc.returncode:
                            print(f"SMC analysis for {symbol} {timeframe} returned code {proc.returncode}; will retry on the next cycle.", flush=True)
                        result = saved_result(symbol, timeframe)
                    if result:
                        publish_cached(symbol, result[0], latest)
        except Exception as exc:
            print(f"Chart learner cycle error: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(max(10, POLL_SECONDS))


if __name__ == "__main__":
    main()
