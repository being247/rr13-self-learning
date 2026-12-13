#!/usr/bin/env python3
"""Pair-specific SMC limit-order walk-forward tuner for RR13.

It uses the available M15 history without requiring a fixed number of years.
Parameters are selected on the first 80% and evaluated on the later 20%. A pair
is ready only if the out-of-sample trade-count, win-rate and expectancy checks pass.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone
from itertools import product

import numpy as np
import pandas as pd


def load_bars(db_path: str, symbol: str) -> pd.DataFrame:
    with sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=ro", uri=True, timeout=30) as db:
        columns = {r[1] for r in db.execute("PRAGMA table_info(bars)")}
        spread_col = "spread" if "spread" in columns else "0 AS spread"
        rows = db.execute(
            f"SELECT time,open,high,low,close,{spread_col} FROM bars "
            "WHERE symbol=? AND timeframe='M15' ORDER BY time",
            (symbol,),
        ).fetchall()
    if not rows:
        raise ValueError(f"No M15 bars found for {symbol}")
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "spread"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df.drop_duplicates("time").sort_values("time").reset_index(drop=True)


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
    for t in range(max(260, swing_len + 4), n):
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
             start: int, end: int, rr: float, min_stop_points: float = 0.0):
    """Conservative M15 simulation of RR13's SMC pending limit order and SL/TP."""
    o = df.open.to_numpy(dtype=float)
    h = df.high.to_numpy(dtype=float)
    l = df.low.to_numpy(dtype=float)
    c = df.close.to_numpy(dtype=float)
    spread = df.spread.to_numpy(dtype=float)
    pending = None
    position = None
    trades: list[float] = []
    wins = 0
    i = start
    while i < end:
        if position is not None:
            p = position
            hit_sl = (l[i] <= p["sl"]) if p["direction"] == 1 else (h[i] + spread[i] >= p["sl"])
            hit_tp = (h[i] >= p["tp"]) if p["direction"] == 1 else (l[i] + spread[i] <= p["tp"])
            if hit_sl or hit_tp:
                # If both levels are touched inside one M15 bar, count the stop first.
                outcome = -1.0 if hit_sl else rr
                if outcome > 0:
                    wins += 1
                trades.append(outcome)
                position = None
            i += 1
            continue

        if pending is not None:
            p = pending
            invalid = (c[i] < p["sl"]) if p["direction"] == 1 else (c[i] > p["sl"])
            expired = i - p["born"] > params["age"]
            if invalid or expired:
                pending = None
            else:
                # Buy limits trigger on Ask; sell limits trigger on Bid. The feed
                # stores historical M15 spread in price units when the broker supplies it.
                filled = (l[i] + spread[i] <= p["entry"]) if p["direction"] == 1 else (h[i] >= p["entry"])
                if filled:
                    position = p
                    hit_sl = (l[i] <= p["sl"]) if p["direction"] == 1 else (h[i] + spread[i] >= p["sl"])
                    hit_tp = (h[i] >= p["tp"]) if p["direction"] == 1 else (l[i] + spread[i] <= p["tp"])
                    if hit_sl or hit_tp:
                        outcome = -1.0 if hit_sl else rr
                        if outcome > 0:
                            wins += 1
                        trades.append(outcome)
                        position = None
                    pending = None

        event = events.get(i)
        if event is not None and position is None:
            pending = None  # A newer valid SMC setup replaces the resting limit order.
            direction, ob_hi, ob_lo, a = event
            entry = ob_hi if direction == 1 else ob_lo
            sl = ob_lo - a * params["buffer"] if direction == 1 else ob_hi + a * params["buffer"]
            risk = abs(entry - sl)
            if risk > max(min_stop_points, 0) and risk <= params["max_sl"] * a:
                tp = entry + risk * rr if direction == 1 else entry - risk * rr
                pending = {"direction": direction, "entry": entry, "sl": sl, "tp": tp,
                           "risk": risk, "born": i}
        i += 1
    total = len(trades)
    rsum = float(sum(trades))
    gross_win = sum(x for x in trades if x > 0)
    gross_loss = abs(sum(x for x in trades if x < 0))
    return {"trades": total, "wins": wins, "win_rate": 100.0 * wins / total if total else 0.0,
            "mean_r": rsum / total if total else 0.0,
            "profit_factor": gross_win / gross_loss if gross_loss else (999.0 if gross_win else 0.0),
            "net_r": rsum}


def simulate_direction(df: pd.DataFrame, atr: np.ndarray, events: dict, params: dict,
                       start: int, end: int, rr: float, direction: int):
    only = {i: e for i, e in events.items() if e[0] == direction}
    return simulate(df, atr, only, params, start, end, rr)


def parameter_grid():
    for swing, lookback, age, buffer, max_sl in product((2, 3, 4), (80, 120), (20, 30), (0.1, 0.2), (2.0, 3.0)):
        yield {"swing_len": swing, "lookback": lookback, "age": age,
               "buffer": buffer, "max_sl": max_sl}


def save_result(db_path: str, symbol: str, result: dict):
    with sqlite3.connect(db_path, timeout=30) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS rr13_smc_results(
          symbol TEXT PRIMARY KEY, base_tf TEXT NOT NULL, config TEXT NOT NULL,
          metrics TEXT NOT NULL, ready INTEGER NOT NULL, latest_bar INTEGER NOT NULL,
          trained_utc INTEGER NOT NULL)""")
        db.execute("""INSERT INTO rr13_smc_results VALUES(?,?,?,?,?,?,?)
          ON CONFLICT(symbol) DO UPDATE SET base_tf=excluded.base_tf,config=excluded.config,
          metrics=excluded.metrics,ready=excluded.ready,latest_bar=excluded.latest_bar,
          trained_utc=excluded.trained_utc""",
                   (symbol, "M15", json.dumps(result["config"], separators=(",", ":")),
                    json.dumps(result, separators=(",", ":")), int(result["ready"]),
                    result["latest_bar"], int(time.time())))


def publish_score(result: dict):
    url = os.environ.get("RR13_SCORE_API_URL", "")
    token = os.environ.get("RR13_SCORE_TOKEN", "")
    if not url or not token:
        print("Score publishing skipped: RR13_SCORE_API_URL or RR13_SCORE_TOKEN is missing.")
        return
    m = result["oos"]
    cfg = result["config"]
    payload = {
        "version": "RR13AI1", "symbol": result["symbol"], "base_tf": "M15",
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
    p.add_argument("--db-path", default=os.environ.get("RR13_MARKET_DB", "/opt/rr13/data/rr13_market.db"))
    p.add_argument("--min-bars", type=int, default=int(os.environ.get("RR13_MIN_M15_BARS", "1000")),
                   help="minimum M15 sample required to run the walk-forward analysis")
    p.add_argument("--rr", type=float, default=3.0)
    p.add_argument("--win-target", type=float, default=60.0)
    p.add_argument("--min-oos-trades", type=int, default=30)
    args = p.parse_args()
    df = load_bars(args.db_path, args.symbol)
    span_years = (df.time.iloc[-1] - df.time.iloc[0]).total_seconds() / (365.25 * 86400)
    latest_bar = int(df.time.iloc[-1].timestamp())
    if len(df) < args.min_bars:
        raise SystemExit(f"Waiting for at least {args.min_bars} M15 bars for {args.symbol}; received {len(df)} bars ({span_years:.2f} years).")
    atr = atr_values(df)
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
        oos = simulate(df, atr, events, config, split, n - 1, args.rr)
        long_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, 1)
        short_oos = simulate_direction(df, atr, events, config, split, n - 1, args.rr, -1)
        result = {"symbol": args.symbol, "base_tf": "M15", "ready": False,
                  "ready_long": False, "ready_short": False, "config": config,
                  "oos": oos, "oos_long": long_oos, "oos_short": short_oos,
                  "training_candidates": 0, "analysis_mode": "default_config_descriptive_only",
                  "history_years": round(span_years, 3), "bars": n, "latest_bar": latest_bar}
        save_result(args.db_path, args.symbol, result)
        publish_score(result)
        print(f"{args.symbol}: no stable training configuration; default-config holdout is descriptive only and the score gate remains closed.")
        print(json.dumps(result, indent=2))
        return
    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    _, _, _, config, events, training = candidates[0]
    # The final 20% is evaluated once and never participates in parameter choice.
    oos = simulate(df, atr, events, config, split, n - 1, args.rr)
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
    result = {"symbol": args.symbol, "base_tf": "M15", "ready": ready,
              "ready_long": ready_long, "ready_short": ready_short, "config": config,
              "oos": oos, "oos_long": long_oos, "oos_short": short_oos,
              "training_folds": training, "training_candidates": len(candidates),
              "history_years": round(span_years, 3), "latest_bar": latest_bar,
              "win_target": args.win_target, "rr": args.rr}
    save_result(args.db_path, args.symbol, result)
    publish_score(result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
