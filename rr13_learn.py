#!/usr/bin/env python3
"""
rr13_learn.py - learn from history and analyse every timeframe for the RR13 EA.

  study : test the rule-based strategies on every timeframe and session, with an
          in-sample / out-of-sample split, and flag only the stable combinations
  train : train a walk-forward-validated model that scores every moment for a 1:3 trade
          (uses M1..D1 features at once) and decides whether it found a real edge
  live  : score the newest closed bar every 30 s and write the file the EA's AI gate reads

Data: --source mt5 (needs `pip install MetaTrader5`, Windows) or --source csv
      (files named <SYMBOL>_<TF>.csv with columns time,open,high,low,close).
Needs: pip install pandas numpy scikit-learn joblib

Every outcome is measured in R: a trade risks 1R (ATR x --mult) and targets --rr R.
At 1:3 the break-even win rate is 25%. Edge only counts if it survives out-of-sample.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
ALL_TFS = list(TF_MIN)
BAR_CAP = {"M1": 400000, "M5": 200000, "M15": 100000, "M30": 60000, "H1": 40000, "H4": 20000, "D1": 5000}
SESSIONS = [("Asia", 0, 7), ("London", 7, 12), ("NY-overlap", 12, 16), ("NY-late", 16, 21), ("Off-hours", 21, 24)]


# ------------------------------------------------------------------ data
_mt5 = None


def mt5_init():
    global _mt5
    if _mt5 is None:
        try:
            import MetaTrader5 as m
        except ImportError:
            sys.exit("MetaTrader5 package missing (Windows only). Use --source csv or: pip install MetaTrader5")
        if not m.initialize():
            sys.exit(f"MT5 initialize failed: {m.last_error()}  (open MT5 and log in first)")
        _mt5 = m
    return _mt5


def load_mt5(symbol, tf, bars):
    m = mt5_init()
    if not m.symbol_select(symbol, True):
        sys.exit(f"Could not select {symbol} in MT5")
    rates = m.copy_rates_from_pos(symbol, getattr(m, "TIMEFRAME_" + tf), 1, bars)  # 1 = skip the forming bar
    if rates is None or len(rates) == 0:
        sys.exit(f"No {tf} data for {symbol}: {m.last_error()}")
    df = pd.DataFrame(rates)
    # MT5 returns bar timestamps as UTC Unix time. Keep them timezone-aware so
    # feature alignment and the score-file contract do not depend on PC locale.
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df[["time", "open", "high", "low", "close"]].reset_index(drop=True)


def load_csv(folder, symbol, tf):
    path = os.path.join(folder, f"{symbol}_{tf}.csv")
    if not os.path.exists(path):
        sys.exit(f"Missing {path} (needs columns: time,open,high,low,close)")
    df = pd.read_csv(path)
    df.columns = [c.lower().strip("<>") for c in df.columns]
    # Naive CSV timestamps are treated as UTC; use --gmt-offset for files
    # exported in broker-local time.
    df["time"] = pd.to_datetime(df["time"], utc=True)
    return df[["time", "open", "high", "low", "close"]].sort_values("time").reset_index(drop=True)


def load_sqlite(path, symbol, tf, bars):
    """Read a synchronized MT5 bar cache shared by the Ubuntu feed service."""
    if not os.path.isfile(path):
        sys.exit(f"Market cache not found: {path}")
    with sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True, timeout=15) as db:
        rows = db.execute(
            "SELECT time, open, high, low, close FROM bars "
            "WHERE symbol=? AND timeframe=? ORDER BY time DESC LIMIT ?",
            (symbol, tf, int(bars)),
        ).fetchall()
    if not rows:
        sys.exit(f"No {tf} bars for {symbol} in {path}")
    rows.reverse()
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df.reset_index(drop=True)


def load_frames(args, tfs, bars=None):
    frames = {}
    for tf in tfs:
        n = min(args.bars, BAR_CAP[tf]) if bars is None else bars.get(tf, 600)
        if args.source == "mt5":
            frames[tf] = load_mt5(args.symbol, tf, n)
        elif args.source == "sqlite":
            frames[tf] = load_sqlite(args.db_path, args.symbol, tf, n)
        else:
            frames[tf] = load_csv(args.csv_dir, args.symbol, tf)
        print(f"  loaded {tf}: {len(frames[tf]):>7} bars  ({frames[tf].time.iloc[0]} -> {frames[tf].time.iloc[-1]})")
    return frames


# ------------------------------------------------------------------ indicators & features
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def atr(df, n=14):
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def tf_features(df, tag):
    c, a = df.close, atr(df)
    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    rng = (df.high - df.low).replace(0, np.nan)
    hh, ll = df.high.rolling(20).max(), df.low.rolling(20).min()
    return pd.DataFrame({
        "time": df.time,
        f"{tag}_d20": (c - e20) / a,                 # distance from EMAs in ATR units (trend + stretch)
        f"{tag}_d50": (c - e50) / a,
        f"{tag}_d200": (c - e200) / a,
        f"{tag}_slope50": (e50 - e50.shift(5)) / a,  # trend direction and strength
        f"{tag}_rsi": rsi(c),                         # momentum
        f"{tag}_atrp": a / c * 100,                   # volatility level
        f"{tag}_atrx": a / a.rolling(100).mean(),     # volatility expanding / contracting
        f"{tag}_pos": (c - ll) / (hh - ll).replace(0, np.nan),  # place in the 20-bar range (structure)
        f"{tag}_body": (c - df.open) / rng,           # candle conviction
        f"{tag}_ret5": (c - c.shift(5)) / a,
    })


def build_dataset(frames, base, gmt_offset):
    """One row per base-timeframe bar. Every timeframe is aligned to its latest
    closed bar at the base bar close, so lower and higher timeframes add no look-ahead."""
    b = frames[base].reset_index(drop=True)
    X = tf_features(b, base)
    X["close_time"] = b.time + pd.to_timedelta(TF_MIN[base], unit="m")
    for tf, df in frames.items():
        if tf == base:
            continue
        df = df.reset_index(drop=True)
        f = tf_features(df, tf).drop(columns="time")
        f["avail"] = df.time + pd.to_timedelta(TF_MIN[tf], unit="m")
        f = f.sort_values("avail")
        X = pd.merge_asof(X, f, left_on="close_time", right_on="avail", direction="backward").drop(columns="avail")
    hour = (X.time.dt.hour - gmt_offset) % 24
    X["hr_sin"] = np.sin(2 * np.pi * hour / 24)
    X["hr_cos"] = np.cos(2 * np.pi * hour / 24)
    X["dow"] = X.time.dt.day_of_week
    return X.reset_index(drop=True)


# ------------------------------------------------------------------ outcomes (triple barrier, in R)
def triple_barrier(df, a, mult, rr, horizon, spread):
    """For every bar: enter at the next open, SL = ATR*mult, TP = rr*SL, look `horizon` bars ahead.
    If SL and TP are both touched inside one bar it counts as a loss (conservative)."""
    n = len(df)
    o, h, l, c, a = df.open.values, df.high.values, df.low.values, df.close.values, np.asarray(a)
    out = {k: np.full(n, np.nan) for k in ("r_long", "r_short", "w_long", "w_short")}
    m = n - horizon - 1
    if m <= 0:
        return pd.DataFrame(out)
    idx = np.arange(m)
    entry, sl = o[idx + 1], a[idx] * mult
    ok = np.isfinite(sl) & (sl > 0)
    sl = np.where(ok, sl, 1.0)
    hw = sliding_window_view(h[1:], horizon)[:m]
    lw = sliding_window_view(l[1:], horizon)[:m]
    cend = c[idx + horizon]
    for side, sign in (("long", 1), ("short", -1)):
        slp, tpp = entry - sign * sl, entry + sign * rr * sl
        hit_sl = (lw <= slp[:, None]) if sign == 1 else (hw >= slp[:, None])
        hit_tp = (hw >= tpp[:, None]) if sign == 1 else (lw <= tpp[:, None])
        fs = np.where(hit_sl.any(1), hit_sl.argmax(1), horizon)
        ft = np.where(hit_tp.any(1), hit_tp.argmax(1), horizon)
        win = ft < fs
        loss = (fs <= ft) & (fs < horizon)
        r = np.where(win, rr, np.where(loss, -1.0, sign * (cend - entry) / sl)) - spread / sl
        out["r_" + side][:m] = np.where(ok, r, np.nan)
        out["w_" + side][:m] = np.where(ok, win.astype(float), np.nan)
    return pd.DataFrame(out)


def summarize(r):
    r = np.asarray(r, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) == 0:
        return 0, 0.0, 0.0, 0.0
    gp, gl = r[r > 0].sum(), -r[r < 0].sum()
    return len(r), (r > 0.5).mean() * 100, r.mean(), (gp / gl if gl > 0 else float("inf"))


def decluster(pos, gap):
    """Keep only trades at least `gap` bars apart, so overlapping outcomes aren't counted as independent."""
    keep = np.zeros(len(pos), dtype=bool)
    last = -10 ** 12
    for i, q in enumerate(pos):
        if q - last >= gap:
            keep[i], last = True, q
    return keep


def honest_t(r, pos, gap):
    r = np.asarray(r, dtype=float)
    fin = np.isfinite(r)
    r, pos = r[fin], np.asarray(pos)[fin]
    return tstat(r[decluster(pos, gap)])


def tstat(r):
    """How many standard errors the mean R is above zero. Needs >= 3 to be taken seriously."""
    r = np.asarray(r, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 30 or r.std() == 0:
        return 0.0
    return float(r.mean() / (r.std() / np.sqrt(len(r))))


# ------------------------------------------------------------------ study: rule-based strategies on every timeframe
def strategy_signals(df, name):
    c = df.close
    if name == "ema_cross":
        f, s = ema(c, 20), ema(c, 50)
        return (f.shift(1) <= s.shift(1)) & (f > s), (f.shift(1) >= s.shift(1)) & (f < s)
    if name == "trend_pullback":
        e, r = ema(c, 200), rsi(c)
        return (c > e) & (r.shift(1) < 40) & (r >= 40), (c < e) & (r.shift(1) > 60) & (r <= 60)
    if name == "ema_pullback":      # the scalper's idea, using the same timeframe for the trend
        f, s, t = ema(c, 9), ema(c, 21), ema(c, 50)
        up = (c > t) & (t > t.shift(3)) & (f > s)
        dn = (c < t) & (t < t.shift(3)) & (f < s)
        return (up & ((df.low <= s) | (df.low.shift(1) <= s.shift(1))) & (c > f) & (c > df.open),
                dn & ((df.high >= s) | (df.high.shift(1) >= s.shift(1))) & (c < f) & (c < df.open))
    raise ValueError(name)


def cmd_study(args):
    print("Loading data...")
    frames = load_frames(args, [t for t in ALL_TFS if t in args.tfs.split(",")])
    rows = []
    for tf, df in frames.items():
        a = atr(df)
        lab = triple_barrier(df, a, args.mult, args.rr, args.horizon, args.spread)
        hour = (df.time.dt.hour - args.gmt_offset) % 24
        split = int(len(df) * 0.7)
        for name in ("ema_cross", "trend_pullback", "ema_pullback"):
            long_sig, short_sig = strategy_signals(df, name)
            r = np.where(long_sig, lab.r_long, np.where(short_sig, lab.r_short, np.nan))
            for sess, h0, h1 in SESSIONS + [("ALL", 0, 24)]:
                mask = ((hour >= h0) & (hour < h1)).values
                rs = r[mask]
                idx = np.where(mask)[0]
                n, win, mean, pf = summarize(rs)
                if n < args.min_trades:
                    continue
                t_h = honest_t(rs, idx, args.horizon)
                _, _, m_in, _ = summarize(rs[idx < split])
                n_out, _, m_out, _ = summarize(rs[idx >= split])
                rows.append(dict(tf=tf, strategy=name, session=sess, trades=n, win_pct=round(win, 1),
                                 mean_R=round(mean, 3), profit_factor=round(pf, 2),
                                 meanR_first70=round(m_in, 3), meanR_last30=round(m_out, 3),
                                 t_stat=round(t_h, 2),
                                 stable=bool(m_in > 0 and m_out > 0 and n_out >= args.min_trades // 3
                                             and t_h >= args.min_t)))
    res = pd.DataFrame(rows).sort_values("mean_R", ascending=False)
    out = f"rr13_study_{args.symbol}.csv"
    res.to_csv(out, index=False)
    print(f"\n{len(res)} combinations with >= {args.min_trades} trades. Break-even is mean_R = 0.\n")
    print(res.head(25).to_string(index=False))
    st = res[res.stable]
    print(f"\nStable = positive in BOTH the first 70% and the last 30% AND t-stat >= {args.min_t:g}: {len(st)} of {len(res)}")
    if len(st):
        print(st.head(15).to_string(index=False))
    else:
        print("None. Do not trust any single positive row above: with this many combinations, "
              "some look good by chance.")
    print(f"\nFull table saved to {out}")


# ------------------------------------------------------------------ train: walk-forward model
def make_model():
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=150,
                                          l2_regularization=2.0, min_samples_leaf=100, random_state=7)


def eval_thresholds(p, r, w, pos, gap, qs=(0.5, 0.8, 0.9, 0.95, 0.98)):
    rows = []
    for q in qs:
        th = float(np.nanquantile(p, q))
        sel = p >= th
        n, win, mean, pf = summarize(r[sel])
        sr = r[sel]
        half = len(sr) // 2
        rows.append(dict(t_stat=round(honest_t(sr, pos[sel], gap), 2), top_pct=round((1 - q) * 100), threshold=round(th, 3), trades=n, win_pct=round(win, 1),
                         mean_R=round(mean, 3), profit_factor=round(pf, 2),
                         first_half=round(float(np.mean(sr[:half])), 3) if half else 0.0,
                         second_half=round(float(np.mean(sr[half:])), 3) if half else 0.0))
    return rows


def _train_one_symbol(args):
    import joblib
    base = args.base
    tfs = ALL_TFS.copy()
    print(f"\nLoading {', '.join(tfs)} for {args.symbol}...")
    frames = load_frames(args, tfs)
    X = build_dataset(frames, base, args.gmt_offset)
    b = frames[base]
    lab = triple_barrier(b, atr(b), args.mult, args.rr, args.horizon, args.spread)
    feats = [c for c in X.columns if c not in ("time", "close_time")]
    n = len(X)
    warm = np.arange(n) >= 250
    artifact = {"feats": feats, "base": base, "tfs": tfs, "mult": args.mult, "rr": args.rr,
                "horizon": args.horizon, "gmt_offset": args.gmt_offset, "spread": args.spread}
    print(f"\n{n} {base} bars, {len(feats)} features across {len(tfs)} timeframes. "
          f"Break-even win rate at 1:{args.rr:g} is {100 / (1 + args.rr):.0f}%.\n")

    side_results = []
    for side in ("long", "short"):
        r, w = lab["r_" + side].values, lab["w_" + side].values
        valid = np.isfinite(r) & warm
        oos_p = np.full(n, np.nan)
        edges = np.linspace(int(n * 0.4), n, args.splits + 1).astype(int)
        for k in range(args.splits):
            tr = np.where(valid[: max(edges[k] - args.horizon, 0)])[0]        # embargo: no label overlap
            te = np.arange(edges[k], edges[k + 1])
            if len(tr) < 1000:
                continue
            cols = [f for f in feats if X.loc[tr, f].nunique() >= 2]   # e.g. D1 EMA200 is empty early on
            m = make_model().fit(X.loc[tr, cols], w[tr].astype(int))
            oos_p[te] = m.predict_proba(X.loc[te, cols])[:, 1]
        ok = np.isfinite(oos_p) & valid
        base_n, base_win, base_mean, _ = summarize(r[ok])
        print(f"=== {side.upper()} (out-of-sample, walk-forward, {args.splits} folds) ===")
        print(f"all bars: n={base_n}  win={base_win:.1f}%  meanR={base_mean:+.3f}")
        table = eval_thresholds(oos_p[ok], r[ok], w[ok], np.where(ok)[0], args.horizon)
        print(pd.DataFrame(table).to_string(index=False))

        best = None
        for row in table:
            if (row["trades"] >= args.min_trades and row["mean_R"] > 0.05
                    and row["first_half"] > 0 and row["second_half"] > 0 and row["t_stat"] >= args.min_t):
                if best is None or row["mean_R"] > best["mean_R"]:
                    best = row
        thr = best["threshold"] if best else 0.0
        print("-> " + (f"edge found: gate threshold {thr}, expected {best['mean_R']:+.3f}R per trade out-of-sample"
                       if best else "NO stable edge found. The gate will stay closed for this direction.") + "\n")
        if best:
            side_results.append({
                "side": side,
                "score": min(best["first_half"], best["second_half"]),
                "mean_R": best["mean_R"],
                "trades": best["trades"],
                "t_stat": best["t_stat"],
            })

        cols = [f for f in feats if X.loc[valid, f].nunique() >= 2]
        final = make_model().fit(X.loc[valid, cols], w[valid].astype(int))
        artifact["model_" + side] = final
        artifact["feats_" + side] = cols
        artifact["thr_" + side] = thr

    model_path = args.model
    if args.all_pairs:
        stem, ext = os.path.splitext(args.model)
        model_path = f"{stem}_{args.symbol.replace('/', '')}{ext or '.joblib'}"
    joblib.dump(artifact, model_path)
    print(f"Saved {model_path}")
    if artifact["thr_long"] == 0 and artifact["thr_short"] == 0:
        print("Result: no usable edge on this data/settings. Keep the AI gate OFF; try more history, "
              "another symbol/base timeframe, or run `study` to see what does work.")
    return {
        "symbol": args.symbol,
        "score": round(max((r["score"] for r in side_results), default=0.0), 3),
        "best_mean_R": round(max((r["mean_R"] for r in side_results), default=0.0), 3),
        "qualified_trades": sum(r["trades"] for r in side_results),
        "qualified_directions": len(side_results),
    }


def available_pairs(args):
    if args.source == "mt5":
        m = mt5_init()
        symbols = m.symbols_get()
        if symbols is None:
            sys.exit(f"Could not list MT5 symbols: {m.last_error()}")
        return sorted({s.name for s in symbols
                       if "Forex" in getattr(s, "path", "")
                       if getattr(s, "currency_base", "") and getattr(s, "currency_profit", "")
                       and s.currency_base != s.currency_profit})
    elif args.source == "sqlite":
        if not os.path.isfile(args.db_path):
            sys.exit(f"Market cache not found: {args.db_path}")
        with sqlite3.connect(f"file:{os.path.abspath(args.db_path)}?mode=ro", uri=True, timeout=15) as db:
            return sorted(row[0] for row in db.execute(
                "SELECT DISTINCT symbol FROM bars WHERE timeframe='M1' ORDER BY symbol"
            ).fetchall())
    else:
        suffix = "_M1.csv"
        return sorted(f[:-len(suffix)] for f in os.listdir(args.csv_dir) if f.endswith(suffix))


def cmd_train(args):
    if not args.all_pairs:
        _train_one_symbol(args)
        return
    pairs = available_pairs(args)
    if not pairs:
        sys.exit("No currency pairs found. MT5 must be logged in with symbols available, or CSV mode needs *_M1.csv files.")
    rescreen = args.refresh_pairs or not os.path.isfile(args.pair_selection)
    if rescreen:
        print(f"Screening {len(pairs)} available currency pairs for stable out-of-sample edges.")
    else:
        try:
            with open(args.pair_selection, encoding="utf-8") as f:
                selection = json.load(f)
            selected = set(selection.get("selected_symbols", []))
        except (OSError, ValueError) as e:
            sys.exit(f"Could not read pair selection {args.pair_selection}: {e}. Use --refresh-pairs to rebuild it.")
        pairs = [symbol for symbol in pairs if symbol in selected]
        print(f"Retraining the {len(pairs)} pair(s) selected in {args.pair_selection}. Use --refresh-pairs to screen all pairs again.")
        if not pairs:
            sys.exit("The saved pair selection has no symbols available in this MT5 account. Use --refresh-pairs.")
    original = args.symbol
    results = []
    for symbol in pairs:
        args.symbol = symbol
        try:
            if args.source == "mt5" and not mt5_init().symbol_select(symbol, True):
                print(f"Skipping {symbol}: MT5 could not select symbol")
                continue
            result = _train_one_symbol(args)
            if result is not None:
                results.append(result)
        except (Exception, SystemExit) as e:
            print(f"Skipping {symbol}: {e}")
    args.symbol = original
    if rescreen:
        ranked = sorted(results, key=lambda r: (r["score"], r["best_mean_R"], r["qualified_trades"]), reverse=True)
        qualified = [r for r in ranked if r["score"] > 0]
        selected = qualified[:args.max_pairs] if args.max_pairs > 0 else qualified
        selection = {
            "max_pairs": args.max_pairs,
            "ranking": "highest conservative out-of-sample mean_R across qualifying directions",
            "selected_symbols": [r["symbol"] for r in selected],
            "ranked_pairs": ranked,
        }
        with open(args.pair_selection, "w", encoding="utf-8") as f:
            json.dump(selection, f, indent=2)
        pd.DataFrame(ranked).to_csv("rr13_pair_rankings.csv", index=False)
        print(f"\nSelected {len(selected)} pair(s) with a stable edge, capped at {args.max_pairs}.")
        print(f"Selection: {args.pair_selection}; full ranking: rr13_pair_rankings.csv")
        if selected:
            print("Selected: " + ", ".join(r["symbol"] for r in selected))
        else:
            print("No pairs passed the stability criteria; the AI gate should remain off.")


# ------------------------------------------------------------------ live: feed the EA's AI gate
def cmd_live(args):
    import joblib
    m = mt5_init() if args.source == "mt5" else None
    out_dir = args.out_dir or (os.path.join(m.terminal_info().data_path, "MQL5", "Files")
                               if m else os.path.join(args.csv_dir if args.source == "csv" else os.path.dirname(args.db_path), "scores"))
    if args.all_pairs:
        models = {}
        stem, ext = os.path.splitext(args.model)
        symbols = available_pairs(args)
        if os.path.isfile(args.pair_selection):
            try:
                with open(args.pair_selection, encoding="utf-8") as f:
                    selected = set(json.load(f).get("selected_symbols", []))
                symbols = [symbol for symbol in symbols if symbol in selected]
                print(f"Using {len(symbols)} selected pair(s) from {args.pair_selection}.")
            except (OSError, ValueError) as e:
                sys.exit(f"Could not read pair selection {args.pair_selection}: {e}")
        for symbol in symbols:
            model_path = f"{stem}_{symbol.replace('/', '')}{ext or '.joblib'}"
            if os.path.isfile(model_path):
                models[symbol] = joblib.load(model_path)
            else:
                print(f"Skipping {symbol}: model not found ({model_path})")
    else:
        models = {args.symbol: joblib.load(args.model)}
    if not models:
        sys.exit("No trained models found. Run train --all-pairs first, or provide --model.")
    os.makedirs(out_dir, exist_ok=True)
    print(f"Writing AI scores for {len(models)} symbol(s) to {out_dir} every {args.every}s. Ctrl+C to stop.")
    bars = {"M1": 800, "M5": 800, "M15": 800, "M30": 800, "H1": 800, "H4": 500, "D1": 350}
    last = {}
    while True:
        for symbol, art in models.items():
            try:
                base, tfs = art["base"], art["tfs"]
                if args.source == "mt5":
                    frames = {tf: load_mt5(symbol, tf, bars[tf]) for tf in tfs}
                elif args.source == "sqlite":
                    frames = {tf: load_sqlite(args.db_path, symbol, tf, bars[tf]) for tf in tfs}
                else:
                    frames = {tf: load_csv(args.csv_dir, symbol, tf) for tf in tfs}
                X = build_dataset(frames, base, art["gmt_offset"])
                row = X.iloc[[-1]]
                pl = float(art["model_long"].predict_proba(row[art["feats_long"]])[0, 1])
                ps = float(art["model_short"].predict_proba(row[art["feats_short"]])[0, 1])
                # Contract v1: Unix UTC timestamps, independent of Windows timezone.
                bar_time = int(row.time.iloc[0].timestamp())
                generated_at = int(time.time())
                if bar_time == last.get(symbol):
                    continue
                score = {
                    "version": "RR13AI1", "symbol": symbol.replace("/", ""), "base_tf": base,
                    "generated_utc": generated_at, "bar_utc": bar_time,
                    "p_long": round(pl, 6), "p_short": round(ps, 6),
                    "thr_long": round(float(art["thr_long"]), 6),
                    "thr_short": round(float(art["thr_short"]), 6),
                }
                if args.score_api_url:
                    if not args.score_api_token:
                        sys.exit("--score-api-url requires --score-api-token or RR13_SCORE_TOKEN")
                    req = urllib.request.Request(
                        args.score_api_url, data=json.dumps(score).encode("utf-8"), method="POST",
                        headers={"Authorization": "Bearer " + args.score_api_token,
                                 "Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=12) as response:
                        if response.status < 200 or response.status >= 300:
                            raise RuntimeError(f"score API returned HTTP {response.status}")
                else:
                    path = os.path.join(out_dir, f"RR13_{symbol.replace('/', '')}_ai.csv")
                    tmp = path + ".tmp"
                    with open(tmp, "w", encoding="ascii", newline="") as f:
                        f.write(f"RR13AI1,{score['symbol']},{base},{generated_at},{bar_time},"
                                f"{pl:.4f},{ps:.4f},{art['thr_long']:.4f},{art['thr_short']:.4f}\n")
                    os.replace(tmp, path)
                last[symbol] = bar_time
                print(f"{symbol} {row.time.iloc[0]}  p_long={pl:.3f} (gate {art['thr_long']:.3f})  "
                      f"p_short={ps:.3f} (gate {art['thr_short']:.3f})")
            except Exception as e:  # keep running; the EA treats a stale file as "gate closed"
                print(f"{symbol} update failed: {e}")
        time.sleep(args.every)


# ------------------------------------------------------------------ cli
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["study", "train", "live"])
    p.add_argument("--symbol", default="EURUSD")
    p.add_argument("--all-pairs", action="store_true", help="train separate pair models, or score their models with live (MT5 symbols or CSV *_M1.csv discovery)")
    p.add_argument("--source", choices=["mt5", "csv", "sqlite"], default="mt5")
    p.add_argument("--csv-dir", default=".")
    p.add_argument("--db-path", default="data/rr13_market.db", help="sqlite: shared market cache fed by the Windows bridge")
    p.add_argument("--bars", type=int, default=100000, help="max bars per timeframe")
    p.add_argument("--tfs", default=",".join(ALL_TFS), help="study: timeframes to test")
    p.add_argument("--base", default="M15", choices=ALL_TFS, help="train/live: decision timeframe; train uses features from every other timeframe")
    p.add_argument("--rr", type=float, default=3.0)
    p.add_argument("--mult", type=float, default=1.5, help="stop = ATR(14) x this")
    p.add_argument("--horizon", type=int, default=48, help="bars to wait for TP/SL")
    p.add_argument("--spread", type=float, default=0.0, help="round-trip cost in PRICE units (EURUSD 1.2 pips = 0.00012)")
    p.add_argument("--gmt-offset", type=int, default=0,
                   help="hours to subtract from source bar timestamps to get GMT; MT5 bars are UTC, so keep 0")
    p.add_argument("--min-trades", type=int, default=150)
    p.add_argument("--min-t", type=float, default=3.0, help="minimum t-stat (std errors above 0) to call an edge real")
    p.add_argument("--splits", type=int, default=5, help="walk-forward folds")
    p.add_argument("--max-pairs", type=int, default=20, help="train/select at most this many stable pairs; 0 means no cap")
    p.add_argument("--refresh-pairs", action="store_true", help="screen all available pairs again and replace the saved selection")
    p.add_argument("--pair-selection", default="rr13_pair_selection.json", help="file used to save/read the all-pairs selection")
    p.add_argument("--model", default="rr13_model.joblib")
    p.add_argument("--out-dir", default="", help="live: MQL5/Files folder (auto-detected from MT5)")
    p.add_argument("--score-api-url", default=os.environ.get("RR13_SCORE_API_URL", ""), help="live: publish latest scores to the configured API")
    p.add_argument("--score-api-token", default=os.environ.get("RR13_SCORE_TOKEN", ""), help="live: bearer token for the score API")
    p.add_argument("--every", type=int, default=30, help="live: seconds between updates")
    args = p.parse_args()
    {"study": cmd_study, "train": cmd_train, "live": cmd_live}[args.command](args)


if __name__ == "__main__":
    main()

