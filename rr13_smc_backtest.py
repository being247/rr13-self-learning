#!/usr/bin/env python3
"""Pair-specific SMC limit-order walk-forward tuner for RR13.

It uses available history for any MT5 timeframe. Parameters are selected on
chronological folds and evaluated on a later holdout. A symbol/timeframe pair is
ready only when its out-of-sample trade-count, win-rate and expectancy checks pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from itertools import product

import numpy as np
import pandas as pd
from rr13_db import connect, ensure_schema
from rr13_market_intelligence import TIMEFRAME_MINUTES, analyze_smc, classify_market_regime


def load_bars(db_path: str, symbol: str, timeframe: str) -> pd.DataFrame:
    with connect(db_path, readonly=True) as db:
        rows = db.execute(
            "SELECT time,open,high,low,close,spread FROM bars "
            "WHERE symbol=? AND timeframe=? ORDER BY time",
            (symbol, timeframe),
        ).fetchall()
    if not rows:
        raise ValueError(f"No {timeframe} bars found for {symbol}")
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "spread"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df.drop_duplicates("time").sort_values("time").reset_index(drop=True)


def load_external_bars(db_path: str, provider: str, symbol: str, timeframe: str):
    """Load one quarantined provider series, joining bid/ask to estimate spread."""
    with connect(db_path, readonly=True) as db:
        instruments = db.execute(
            "SELECT DISTINCT instrument FROM rr13_external_bars "
            "WHERE provider=? AND mapped_symbol=? AND timeframe=? AND price_side='bid'",
            (provider, symbol, timeframe),
        ).fetchall()
        if not instruments:
            raise ValueError(f"No {provider} {timeframe} reference bars found for {symbol}")
        if len(instruments) != 1:
            raise ValueError(f"Multiple {provider} instruments map to {symbol}; select one explicitly")
        instrument = str(instruments[0][0])
        version_row = db.execute(
            "SELECT MAX(data_version) FROM rr13_external_bars "
            "WHERE provider=? AND instrument=? AND mapped_symbol=? AND timeframe=? AND price_side='bid'",
            (provider, instrument, symbol, timeframe),
        ).fetchone()
        version = str(version_row[0])
        rows = db.execute(
            "SELECT b.time,b.open,b.high,b.low,b.close,MAX(0,COALESCE(a.close-b.close,0)) AS spread "
            "FROM rr13_external_bars b LEFT JOIN rr13_external_bars a "
            "ON a.provider=b.provider AND a.instrument=b.instrument AND a.mapped_symbol=b.mapped_symbol "
            "AND a.timeframe=b.timeframe AND a.time=b.time AND a.data_version=b.data_version "
            "AND a.price_side='ask' "
            "WHERE b.provider=? AND b.instrument=? AND b.mapped_symbol=? AND b.timeframe=? "
            "AND b.price_side='bid' AND b.data_version=? ORDER BY b.time",
            (provider, instrument, symbol, timeframe, version),
        ).fetchall()
    if not rows:
        raise ValueError(f"No {provider} {timeframe} reference bars found for {symbol}")
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "spread"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df.drop_duplicates("time").sort_values("time").reset_index(drop=True), instrument, version


def atr_values(df: pd.DataFrame, period: int = 14) -> np.ndarray:
    prev = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - prev).abs(), (df.low - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean().to_numpy(dtype=float)


def bos_events(df: pd.DataFrame, atr: np.ndarray, swing_len: int, lookback: int):
    """Match RR13's confirmed-swing BOS and nearest opposing candle order block."""
    h = df.high.to_numpy(dtype=float)
    l = df.low.to_numpy(dtype=float)
    o = df.open.to_numpy(dtype=float)
    c = df.close.to_numpy(dtype=float)
    n = len(df)
    mask_hi = np.zeros(n, dtype=bool)
    mask_lo = np.zeros(n, dtype=bool)
    left, right = swing_len, n - swing_len
    if right - left <= 0:
        return {}
    center_h, center_l = h[left:right], l[left:right]
    hi_ok, lo_ok = np.ones(len(center_h), dtype=bool), np.ones(len(center_l), dtype=bool)
    for j in range(1, swing_len + 1):
        hi_ok &= (center_h > h[left-j:right-j]) & (center_h >= h[left+j:right+j])
        lo_ok &= (center_l < l[left-j:right-j]) & (center_l <= l[left+j:right+j])
    mask_hi[left:right], mask_lo[left:right] = hi_ok, lo_ok
    idx = np.arange(n, dtype=np.int64)
    last_hi = np.maximum.accumulate(np.where(mask_hi, idx, -1))
    last_lo = np.maximum.accumulate(np.where(mask_lo, idx, -1))
    events = {}
    for t in range(max(30, swing_len * 2 + 6), n):
        # In the EA's series array a pivot must be at least swing_len+2 bars
        # behind the newest closed bar before it can be considered confirmed.
        eligible = t - (swing_len + 2)
        low_bound = max(swing_len, t - lookback + swing_len + 1)
        if eligible < 0 or not np.isfinite(atr[t]) or atr[t] <= 0:
            continue
        sh, sl = int(last_hi[eligible]), int(last_lo[eligible])
        direction = 0
        pivot = -1
        if sh >= low_bound and c[t] > h[sh] and c[t-1] <= h[sh]:
            direction, pivot = 1, sh
        elif sl >= low_bound and c[t] < l[sl] and c[t-1] >= l[sl]:
            direction, pivot = -1, sl
        if not direction:
            continue
        # The EA searches the impulse segment from the newest closed bar back
        # through the broken swing, then the first opposing candle, at most 5 older bars.
        span = np.arange(t, pivot - 1, -1, dtype=int)
        if len(span) == 0:
            continue
        origin = int(span[np.argmin(l[span])]) if direction == 1 else int(span[np.argmax(h[span])])
        ob = origin
        for k in range(origin, max(-1, origin - 6), -1):
            if (direction == 1 and c[k] < o[k]) or (direction == -1 and c[k] > o[k]):
                ob = k
                break
        events[t] = (direction, float(h[ob]), float(l[ob]), float(atr[t]))
    return events


def simulate(df: pd.DataFrame, atr: np.ndarray, events: dict, params: dict,
             start: int, end: int, rr: float, min_stop_points: float = 0.0,
             record_trades: bool = False):
    """Conservative selected-timeframe simulation of an SMC limit order and SL/TP."""
    o = df.open.to_numpy(dtype=float)
    h = df.high.to_numpy(dtype=float)
    l = df.low.to_numpy(dtype=float)
    c = df.close.to_numpy(dtype=float)
    spread = df.spread.to_numpy(dtype=float)
    pending = None
    position = None
    trades: list[float] = []
    trade_log: list[dict] = []
    wins = 0
    i = start
    def record_setup(setup: dict, index: int, status: str, reason: str):
        if not record_trades:
            return
        direction = "buy" if setup["direction"] == 1 else "sell"
        filled_at = setup.get("filled")
        trade_log.append({
            "signal_time": int(df.time.iloc[setup["born"]].timestamp()),
            "opened_at": int(df.time.iloc[filled_at].timestamp()) if filled_at is not None else None,
            "closed_at": int(df.time.iloc[index].timestamp()) if status in ("win", "loss") else None,
            "updated_at": int(df.time.iloc[index].timestamp()),
            "direction": direction, "entry_price": float(setup["entry"]),
            "stop_loss": float(setup["sl"]), "take_profit": float(setup["tp"]),
            "exit_price": None, "outcome": status, "status": status,
            "outcome_r": None, "close_reason": reason,
            "duration_bars": int(index - filled_at) if filled_at is not None else int(index - setup["born"]),
        })
    def record_close(position: dict, index: int, outcome: float, hit_sl: bool):
        if not record_trades:
            return
        filled_at = position.get("filled", position["born"])
        trade_log.append({
            "signal_time": int(df.time.iloc[position["born"]].timestamp()),
            "opened_at": int(df.time.iloc[filled_at].timestamp()),
            "closed_at": int(df.time.iloc[index].timestamp()),
            "updated_at": int(df.time.iloc[index].timestamp()),
            "direction": "buy" if position["direction"] == 1 else "sell",
            "entry_price": float(position["entry"]),
            "stop_loss": float(position["sl"]),
            "take_profit": float(position["tp"]),
            "exit_price": float(position["sl"] if hit_sl else position["tp"]),
            "outcome": "loss" if hit_sl else "win",
            "status": "loss" if hit_sl else "win",
            "outcome_r": float(outcome),
            "close_reason": "stop_loss" if hit_sl else "take_profit",
            "duration_bars": int(index - filled_at),
        })
    while i < end:
        if position is not None:
            p = position
            hit_sl = (l[i] <= p["sl"]) if p["direction"] == 1 else (h[i] + spread[i] >= p["sl"])
            hit_tp = (h[i] >= p["tp"]) if p["direction"] == 1 else (l[i] + spread[i] <= p["tp"])
            if hit_sl or hit_tp:
                # If both levels are touched inside one bar, count the stop first.
                outcome = -1.0 if hit_sl else rr
                if outcome > 0:
                    wins += 1
                trades.append(outcome)
                record_close(p, i, outcome, hit_sl)
                position = None
            i += 1
            continue

        if pending is not None:
            p = pending
            invalid = (c[i] < p["sl"]) if p["direction"] == 1 else (c[i] > p["sl"])
            expired = i - p["born"] > params["age"]
            if invalid or expired:
                record_setup(p, i, "invalidated" if invalid else "expired",
                             "price_invalidated_before_fill" if invalid else "limit_expired_unfilled")
                pending = None
            else:
                # Buy limits trigger on Ask; sell limits trigger on Bid. The feed
                # stores historical spread in price units when the broker supplies it.
                filled = (l[i] + spread[i] <= p["entry"]) if p["direction"] == 1 else (h[i] >= p["entry"])
                if filled:
                    p["filled"] = i
                    position = p
                    hit_sl = (l[i] <= p["sl"]) if p["direction"] == 1 else (h[i] + spread[i] >= p["sl"])
                    hit_tp = (h[i] >= p["tp"]) if p["direction"] == 1 else (l[i] + spread[i] <= p["tp"])
                    if hit_sl or hit_tp:
                        outcome = -1.0 if hit_sl else rr
                        if outcome > 0:
                            wins += 1
                        trades.append(outcome)
                        record_close(p, i, outcome, hit_sl)
                        position = None
                    pending = None

        event = events.get(i)
        if event is not None and position is None:
            if pending is not None:
                record_setup(pending, i, "cancelled", "replaced_by_newer_smc_setup")
                pending = None
            direction, ob_hi, ob_lo, a = event
            entry = ob_hi if direction == 1 else ob_lo
            sl = ob_lo - a * params["buffer"] if direction == 1 else ob_hi + a * params["buffer"]
            risk = abs(entry - sl)
            if risk > max(min_stop_points, 0) and risk <= params["max_sl"] * a:
                tp = entry + risk * rr if direction == 1 else entry - risk * rr
                pending = {"direction": direction, "entry": entry, "sl": sl, "tp": tp,
                           "risk": risk, "born": i}
        i += 1
    if position is not None:
        record_setup(position, end - 1, "open_at_end", "holdout_ended_before_exit")
    elif pending is not None:
        record_setup(pending, end - 1, "unfilled_at_end", "holdout_ended_before_fill_or_expiry")
    total = len(trades)
    rsum = float(sum(trades))
    gross_win = sum(x for x in trades if x > 0)
    gross_loss = abs(sum(x for x in trades if x < 0))
    result = {"trades": total, "wins": wins, "win_rate": 100.0 * wins / total if total else 0.0,
              "mean_r": rsum / total if total else 0.0,
              "profit_factor": gross_win / gross_loss if gross_loss else (999.0 if gross_win else 0.0),
              "net_r": rsum}
    if record_trades:
        result["trade_log"] = trade_log
    return result


def simulate_direction(df: pd.DataFrame, atr: np.ndarray, events: dict, params: dict,
                       start: int, end: int, rr: float, direction: int):
    only = {i: e for i, e in events.items() if e[0] == direction}
    return simulate(df, atr, only, params, start, end, rr)


def parameter_grid():
    for swing, lookback, age, buffer, max_sl in product((2, 3, 4), (80, 120), (20, 30), (0.1, 0.2), (2.0, 3.0)):
        yield {"swing_len": swing, "lookback": lookback, "age": age,
               "buffer": buffer, "max_sl": max_sl}


def save_result(db_path: str, symbol: str, timeframe: str, result: dict, dataset_version: str,
                dataset_source: str = "mt5_broker_bars"):
    config = json.dumps(result["config"], separators=(",", ":"))
    metrics = json.dumps(result, separators=(",", ":"))
    now = int(time.time())
    run_id = uuid.uuid4().hex
    with connect(db_path) as db:
        ensure_schema(db)
        if dataset_source == "mt5_broker_bars":
            db.execute("INSERT INTO rr13_smc_results_v2 VALUES(?,?,?,?,?,?,?) "
                       "ON CONFLICT(symbol,timeframe) DO UPDATE SET config=excluded.config,metrics=excluded.metrics,ready=excluded.ready,latest_bar=excluded.latest_bar,trained_utc=excluded.trained_utc",
                       (symbol, timeframe, config, metrics, int(result["ready"]), result["latest_bar"], now))
            # Only broker-feed results can update the EA's live score cache.
            if timeframe == "M15":
                db.execute("CREATE TABLE IF NOT EXISTS rr13_smc_results(symbol TEXT PRIMARY KEY,base_tf TEXT NOT NULL,config TEXT NOT NULL,metrics TEXT NOT NULL,ready INTEGER NOT NULL,latest_bar INTEGER NOT NULL,trained_utc INTEGER NOT NULL)")
                db.execute("INSERT INTO rr13_smc_results VALUES(?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET base_tf=excluded.base_tf,config=excluded.config,metrics=excluded.metrics,ready=excluded.ready,latest_bar=excluded.latest_bar,trained_utc=excluded.trained_utc",
                           (symbol, timeframe, config, metrics, int(result["ready"]), result["latest_bar"], now))
        db.execute(
            "INSERT INTO rr13_backtest_runs "
            "(run_id,symbol,timeframe,dataset_source,dataset_version,segment,started_utc,completed_utc,metrics,status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (run_id, symbol, timeframe, dataset_source, dataset_version,
             "chronological_20pct_holdout", now, now, metrics, "completed"),
        )


def persist_structure_events(db_path: str, symbol: str, timeframe: str, df: pd.DataFrame,
                             source: str = "exness_mt5"):
    """Persist source-labelled, confirmed SMC events for later pattern research."""
    events = analyze_smc(df)
    counts: dict[str, int] = {}
    rows = []
    version_payload = pd.util.hash_pandas_object(
        df[["time", "open", "high", "low", "close"]], index=True).values.tobytes()
    source_version = hashlib.sha256(version_payload).hexdigest()
    for event in events:
        counts[event.kind] = counts.get(event.kind, 0) + 1
        stamp = int(pd.Timestamp(event.timestamp).timestamp())
        details = json.dumps(event.details, separators=(",", ":"), default=lambda value: value.item() if hasattr(value, "item") else str(value))
        event_id = hashlib.sha256(json.dumps([symbol, timeframe, source_version, stamp,
                                               event.kind, event.direction, event.level, details],
                                              separators=(",", ":"), default=str).encode()).hexdigest()
        rows.append((event_id, symbol, timeframe, source_version, source, stamp,
                     event.kind, event.direction, event.level, details))
    with connect(db_path) as db:
        ensure_schema(db)
        db.executemany(
            "INSERT INTO rr13_smc_event_records(event_id,symbol,timeframe,source_version,source,time,event_kind,direction,level,details) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(event_id) DO NOTHING",
            rows,
        )
    return {"event_count": len(events), "event_counts": counts,
            "regime": classify_market_regime(df)}


def publish_score(result: dict):
    url = os.environ.get("RR13_SCORE_API_URL", "")
    token = os.environ.get("RR13_SCORE_TOKEN", "")
    if not url or not token:
        print("Score publishing skipped: RR13_SCORE_API_URL or RR13_SCORE_TOKEN is missing.")
        return
    m = result["oos"]
    cfg = result["config"]
    payload = {
        "version": "RR13AI1", "symbol": result["symbol"], "base_tf": result["base_tf"],
        "generated_utc": str(int(time.time())), "bar_utc": str(result["latest_bar"]),
        "p_long": 1 if result["ready_long"] else 0, "p_short": 1 if result["ready_short"] else 0,
        "thr_long": 0.6 if result["ready_long"] else 0,
        "thr_short": 0.6 if result["ready_short"] else 0,
        "smc_ready": bool(result["ready"]), "smc_swing_len": cfg["swing_len"],
        "smc_lookback": cfg["lookback"], "smc_ob_max_age_bars": cfg["age"],
        "smc_sl_buffer_atr": cfg["buffer"], "smc_max_sl_atr": cfg["max_sl"],
        "smc_win_rate": m["win_rate"], "smc_trades": m["trades"],
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as response:
        if response.status not in (200, 202):
            raise RuntimeError(f"Score API returned HTTP {response.status}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbol", required=True)
    p.add_argument("--data-source", choices=("broker", "dukascopy"), default="broker",
                   help="Use broker bars for live-gate training, or Dukascopy reference bars for research-only backtests")
    p.add_argument("--timeframe", choices=TIMEFRAME_MINUTES, default="M15")
    p.add_argument("--db-path", default=os.environ.get("RR13_MARKET_DB", "/opt/rr13/data/rr13_market.db"))
    p.add_argument("--min-bars", type=int, default=None,
                   help="minimum sample; defaults to a timeframe-specific warm-up")
    p.add_argument("--rr", type=float, default=3.0)
    p.add_argument("--win-target", type=float, default=60.0)
    p.add_argument("--min-oos-trades", type=int, default=30)
    args = p.parse_args()
    minutes = TIMEFRAME_MINUTES[args.timeframe]
    if args.timeframe == "MN1":
        default_min_bars = 24
    elif args.timeframe == "W1":
        default_min_bars = 80
    elif args.timeframe == "D1":
        default_min_bars = 250
    elif minutes is not None and minutes <= 30:
        default_min_bars = 1000
    else:
        default_min_bars = 400
    min_bars = args.min_bars or int(os.environ.get("RR13_MIN_BARS_" + args.timeframe, default_min_bars))
    if args.data_source == "dukascopy":
        df, provider_instrument, provider_version = load_external_bars(
            args.db_path, "dukascopy", args.symbol, args.timeframe)
        dataset_source = "dukascopy_reference"
        structure_source = "dukascopy"
    else:
        df = load_bars(args.db_path, args.symbol, args.timeframe)
        provider_instrument = None
        provider_version = None
        dataset_source = "mt5_broker_bars"
        structure_source = "exness_mt5"
    span_years = (df.time.iloc[-1] - df.time.iloc[0]).total_seconds() / (365.25 * 86400)
    latest_bar = int(df.time.iloc[-1].timestamp())
    dataset_version = hashlib.sha256(
        pd.util.hash_pandas_object(df[["time", "open", "high", "low", "close", "spread"]], index=True)
        .values.tobytes()
    ).hexdigest()
    if provider_version:
        dataset_version = f"{provider_instrument}:{provider_version}:{dataset_version}"
    if len(df) < min_bars:
        raise SystemExit(f"Waiting for at least {min_bars} {args.timeframe} bars for {args.symbol}; received {len(df)} bars ({span_years:.2f} years).")
    atr = atr_values(df)
    structure_report = persist_structure_events(args.db_path, args.symbol, args.timeframe, df,
                                                source=structure_source)
    n = len(df)
    split = int(n * 0.8)
    candidates = []
    for params in parameter_grid():
        events = bos_events(df, atr, params["swing_len"], params["lookback"])
        # Choose only from the first 80% using three chronological, non-overlapping folds.
        fold_edges = [(int(split * .40), int(split * .60)),
                      (int(split * .60), int(split * .80)),
                      (int(split * .80), split)]
        fold_results = [simulate(df, atr, events, params, a, b, args.rr) for a, b in fold_edges]
        total = sum(x["trades"] for x in fold_results)
        if total < 60 or any(x["trades"] < 15 for x in fold_results):
            continue
        min_win = min(x["win_rate"] for x in fold_results)
        mean_r = min(x["mean_r"] for x in fold_results)
        if mean_r <= 0:
            continue
        candidates.append((min_win, mean_r, total, params, events, fold_results))
    if not candidates:
        # Still report what the default SMC setup did on the chronological
        # holdout. This is descriptive only: without a stable training choice,
        # never approve it for live execution, regardless of these metrics.
        config = {"swing_len": 3, "lookback": 120, "age": 30, "buffer": 0.2, "max_sl": 3.0}
        events = bos_events(df, atr, config["swing_len"], config["lookback"])
        oos = simulate(df, atr, events, config, split, n - 1, args.rr, record_trades=True)
        backtested_trades = oos.pop("trade_log", [])
        long_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, 1)
        short_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, -1)
        result = {"symbol": args.symbol, "base_tf": args.timeframe, "ready": False,
                  "ready_long": False, "ready_short": False, "config": config,
                  "oos": oos, "oos_long": long_oos, "oos_short": short_oos,
                  "training_candidates": 0, "analysis_mode": "default_config_descriptive_only",
                  "history_years": round(span_years, 3), "bars": n, "latest_bar": latest_bar,
                  "structure_analysis": structure_report, "backtested_trades": backtested_trades,
                  "setup_log_version": 1}
        save_result(args.db_path, args.symbol, args.timeframe, result, dataset_version, dataset_source)
        if dataset_source == "mt5_broker_bars":
            publish_score(result)
        print(f"{args.symbol}: no stable training configuration; default-config holdout is descriptive only and the score gate remains closed.")
        print(json.dumps(result, indent=2))
        return
    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    _, _, _, config, events, training = candidates[0]
    # The final 20% is evaluated once and never participates in parameter choice.
    oos = simulate(df, atr, events, config, split, n - 1, args.rr, record_trades=True)
    backtested_trades = oos.pop("trade_log", [])
    # This current SMC signal generator is symmetric; hold readiness per side only
    # after direction-specific outcomes meet the full OOS threshold.
    # Detailed direction statistics are calculated in simulate_dir below.
    long_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, 1)
    short_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, -1)
    combined_ready = (oos["trades"] >= args.min_oos_trades
                      and oos["win_rate"] > args.win_target and oos["mean_r"] > 0)
    ready_long = (combined_ready and long_oos["trades"] >= args.min_oos_trades
                  and long_oos["win_rate"] > args.win_target and long_oos["mean_r"] > 0)
    ready_short = (combined_ready and short_oos["trades"] >= args.min_oos_trades
                   and short_oos["win_rate"] > args.win_target and short_oos["mean_r"] > 0)
    ready = ready_long or ready_short
    result = {"symbol": args.symbol, "base_tf": args.timeframe, "ready": ready,
              "ready_long": ready_long, "ready_short": ready_short, "config": config,
              "oos": oos, "oos_long": long_oos, "oos_short": short_oos,
              "training_folds": training, "training_candidates": len(candidates),
              "history_years": round(span_years, 3), "latest_bar": latest_bar,
              "structure_analysis": structure_report,
              "win_target": args.win_target, "rr": args.rr,
              "backtested_trades": backtested_trades, "setup_log_version": 1}
    save_result(args.db_path, args.symbol, args.timeframe, result, dataset_version, dataset_source)
    if dataset_source == "mt5_broker_bars":
        publish_score(result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
