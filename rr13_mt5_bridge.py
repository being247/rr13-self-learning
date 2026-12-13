#!/usr/bin/env python3
"""Windows-side MT5 bridge: attached-chart bars and deal history to Ubuntu."""
from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
STRATEGIES = {"smc": "SMC", "lb": "London Breakout", "tpb": "Trend Pullback",
              "ema": "EMA Cross", "scalp": "Scalper"}
BATCH_SIZE = 5000
FEED_SSL_CONTEXT = None


def post_json(url, token, payload, feed_request=False):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    })
    context = FEED_SSL_CONTEXT if feed_request else None
    with urllib.request.urlopen(req, timeout=20, context=context) as response:
        response.read()
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"{url} returned HTTP {response.status}")


def fetch_selection(url, token):
    req = urllib.request.Request(url, method="GET", headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=12, context=FEED_SSL_CONTEXT) as response:
        data = json.loads(response.read().decode("utf-8"))
    symbols = data.get("selected_symbols", [])
    if not isinstance(symbols, list):
        raise RuntimeError("selection API returned an invalid selected_symbols field")
    return sorted({s for s in symbols if isinstance(s, str) and s})


def symbols_for(args):
    if args.symbols:
        return [s.strip() for s in args.symbols.split(",") if s.strip()]
    if args.follow_charts:
        try:
            return fetch_selection(args.selection_url, args.feed_token)
        except Exception as exc:
            print(f"Chart registrations not ready; waiting: {exc}")
            return []
    if args.follow_selection:
        try:
            selected = fetch_selection(args.selection_url, args.feed_token)
            if selected:
                return selected
        except Exception as exc:
            print(f"Pair selection not ready; using initial symbol discovery: {exc}")
    if not args.all_forex and os.path.isfile(args.selection_file):
        with open(args.selection_file, encoding="utf-8") as f:
            selected = json.load(f).get("selected_symbols", [])
        if selected:
            return sorted(set(selected))
    if not args.all_forex:
        raise SystemExit("Set --symbols, provide a selection file, or use --all-forex for first screening.")
    available = mt5.symbols_get()
    if available is None:
        raise SystemExit(f"Could not list MT5 symbols: {mt5.last_error()}")
    return sorted({s.name for s in available
                   if "Forex" in getattr(s, "path", "")
                   and getattr(s, "currency_base", "") and getattr(s, "currency_profit", "")
                   and s.currency_base != s.currency_profit})


def send_bar_batch(url, token, symbol, tf, batch):
    info = mt5.symbol_info(symbol)
    point = float(getattr(info, "point", 0.0)) if info else 0.0
    bars = [{"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]),
             "low": float(r["low"]), "close": float(r["close"]),
             "spread": float(r["spread"]) * point if "spread" in (r.dtype.names or ()) else 0.0}
            for r in batch]
    post_json(url, token, {"symbol": symbol, "timeframe": tf, "bars": bars}, feed_request=True)


def backfill(symbols, url, token, history_bars, history_years, last_bar, timeframes=TIMEFRAMES):
    for symbol in symbols:
        if not mt5.symbol_select(symbol, True):
            print(f"Skip {symbol}: MT5 symbol_select failed: {mt5.last_error()}")
            continue
        for tf in timeframes:
            timeframe = getattr(mt5, "TIMEFRAME_" + tf)
            if history_bars > 0 or tf == "M15" and timeframes == ("M15",):
                # The attached-chart workflow needs a fixed five-year M15 span.
                # Request small position ranges: some terminals reject very
                # large single count requests as invalid parameters. Position 1
                # starts at the most recent completed bar, so reverse the chunks
                # before uploading to store history in chronological order.
                count = history_bars or round(history_years * 365.25 * 24 * 60 / 15)
                chunks = []
                start_pos = 1
                fetched = 0
                while fetched < count:
                    requested = min(BATCH_SIZE, count - fetched)
                    batch = mt5.copy_rates_from_pos(symbol, timeframe, start_pos, requested)
                    if batch is None or len(batch) == 0:
                        if not chunks:
                            print(f"Skip history {symbol} {tf}: {mt5.last_error()}")
                        else:
                            print(f"History ended for {symbol} {tf} after {fetched} bars: {mt5.last_error()}")
                        break
                    chunks.append(batch)
                    received = len(batch)
                    fetched += received
                    start_pos += received
                    if received < requested:
                        break
                if not chunks:
                    continue
                try:
                    for batch in reversed(chunks):
                        send_bar_batch(url, token, symbol, tf, batch)
                    last_bar[(symbol, tf)] = max(int(batch[-1]["time"]) for batch in chunks)
                    print(f"Loaded {symbol} {tf}: {fetched} closed bars")
                except Exception as exc:
                    print(f"Upload failed {symbol} {tf}: {exc}")
                continue
            else:
                end = datetime.now(timezone.utc)
                start = end - timedelta(days=round(history_years * 365.25))
                rates = mt5.copy_rates_range(symbol, timeframe, start, end)
            if rates is None or len(rates) == 0:
                print(f"Skip history {symbol} {tf}: {mt5.last_error()}")
                continue
            try:
                for start in range(0, len(rates), BATCH_SIZE):
                    send_bar_batch(url, token, symbol, tf, rates[start:start + BATCH_SIZE])
                last_bar[(symbol, tf)] = int(rates[-1]["time"])
                print(f"Loaded {symbol} {tf}: {len(rates)} closed bars")
            except Exception as exc:
                print(f"Upload failed {symbol} {tf}: {exc}")


def sync_new_bars(symbols, url, token, last_bar, timeframes=TIMEFRAMES):
    for symbol in symbols:
        for tf in timeframes:
            rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, "TIMEFRAME_" + tf), 1, 5)
            if rates is None or len(rates) == 0:
                continue
            cursor = last_bar.get((symbol, tf), 0)
            fresh = rates[rates["time"] > cursor]
            if len(fresh) == 0:
                continue
            try:
                send_bar_batch(url, token, symbol, tf, fresh)
                last_bar[(symbol, tf)] = int(fresh[-1]["time"])
            except Exception as exc:
                print(f"Incremental upload failed {symbol} {tf}: {exc}")


def strategy_from_comment(comment):
    tag = comment[5:] if comment.startswith("RR13 ") else comment.lower().replace("rr13", "").strip()
    return STRATEGIES.get(tag, "Unknown")


def deal_time(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat().replace("+00:00", "Z")


def trade_snapshots(args):
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.history_days) if args.history_days else datetime(1970, 1, 1, tzinfo=timezone.utc)
    deals = mt5.history_deals_get(start, end)
    if deals is None:
        print(f"MT5 deal history unavailable: {mt5.last_error()}")
        return []
    groups = {}
    for d in deals:
        if int(getattr(d, "magic", 0)) != args.magic or not getattr(d, "position_id", 0):
            continue
        item = groups.setdefault(int(d.position_id), {"deals": [], "symbol": d.symbol})
        item["deals"].append(d)
    active = {}
    positions = mt5.positions_get()
    if positions:
        for p in positions:
            if int(getattr(p, "magic", 0)) == args.magic:
                active[int(getattr(p, "identifier", p.ticket))] = p
    currency = getattr(mt5.account_info(), "currency", "") if mt5.account_info() else ""
    result = []
    for position_id, group in groups.items():
        ds = sorted(group["deals"], key=lambda d: (int(d.time_msc), int(d.ticket)))
        entries = [d for d in ds if d.entry == mt5.DEAL_ENTRY_IN]
        exits = [d for d in ds if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)]
        if not entries:
            continue
        first = entries[0]
        entry_volume = sum(float(d.volume) for d in entries)
        if entry_volume <= 0:
            continue
        entry_price = sum(float(d.volume) * float(d.price) for d in entries) / entry_volume
        side = "buy" if first.type == mt5.DEAL_TYPE_BUY else "sell"
        close_volume = sum(float(d.volume) for d in exits)
        closed = position_id not in active and close_volume >= entry_volume - 1e-8
        selected = active.get(position_id)
        exit_volume = close_volume or 0.0
        exit_price = (sum(float(d.volume) * float(d.price) for d in exits) / exit_volume) if exit_volume else None
        realized = sum(float(d.profit) + float(d.swap) + float(d.commission) for d in ds)
        close_time = max((int(d.time) for d in exits), default=None) if closed else None
        last_exit = max(exits, key=lambda d: (int(d.time_msc), int(d.ticket))) if exits else None
        payload = {
            "trade_id": str(position_id), "symbol": group["symbol"],
            "strategy": strategy_from_comment(first.comment), "direction": side,
            "status": "closed" if closed else "open", "opened_at": deal_time(first.time),
            "closed_at": deal_time(close_time) if close_time else None,
            "volume": round(entry_volume, 8), "entry_price": round(entry_price, 10),
            "exit_price": round(exit_price, 10) if exit_price is not None else None,
            "pnl": round(realized, 8), "currency": currency,
            "close_reason": str(getattr(last_exit, "reason", "")) if last_exit else "",
            "stop_loss": round(float(selected.sl), 10) if selected else None,
            "take_profit": round(float(selected.tp), 10) if selected else None,
            "updated_utc": deal_time(int(ds[-1].time)),
        }
        result.append(payload)
    return result


def sync_trades(args, sent):
    if not args.trades_url:
        return
    token = args.trade_token or os.environ.get("RR13_TRADE_TOKEN", "")
    if not token:
        print("Trade sync disabled: set RR13_TRADE_TOKEN or --trade-token.")
        return
    for item in trade_snapshots(args):
        key = item["symbol"] + ":" + item["trade_id"]
        fingerprint = json.dumps(item, sort_keys=True, separators=(",", ":"))
        if sent.get(key) == fingerprint:
            continue
        try:
            post_json(args.trades_url, token, item)
            sent[key] = fingerprint
            print(f"Synced {item['status']} {item['symbol']} {item['strategy']} {item['direction']} {item['trade_id']}")
        except Exception as exc:
            print(f"Trade sync failed {key}: {exc}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--terminal", default="", help="optional path to terminal64.exe")
    p.add_argument("--symbols", default="", help="comma-separated broker symbols")
    p.add_argument("--all-forex", action="store_true", help="sync every broker Forex symbol")
    p.add_argument("--follow-charts", action="store_true", help="sync only symbols with a recently attached RR13 EA chart")
    p.add_argument("--selection-file", default="rr13_pair_selection.json")
    p.add_argument("--follow-selection", action="store_true", help="read the protected active pair list from Ubuntu")
    p.add_argument("--history-bars", type=int, default=0, help="fixed history count; 0 downloads --history-years")
    p.add_argument("--history-years", type=float, default=5.0, help="backfill this many years for each selected timeframe")
    p.add_argument("--feed-url", default=os.environ.get("RR13_FEED_URL", ""), help="Ubuntu /api/bars URL")
    p.add_argument("--feed-token", default=os.environ.get("RR13_FEED_TOKEN", ""))
    p.add_argument("--feed-ca", default=os.environ.get("RR13_FEED_CA", ""), help="CA certificate file for the Ubuntu feed TLS endpoint")
    p.add_argument("--selection-url", default=os.environ.get("RR13_SELECTION_URL", ""), help="Ubuntu /api/selection URL")
    p.add_argument("--selection-refresh", type=int, default=300, help="seconds between active pair list checks")
    p.add_argument("--trades-url", default=os.environ.get("RR13_TRADES_URL", ""), help="Ubuntu /api/trades URL")
    p.add_argument("--trade-token", default=os.environ.get("RR13_TRADE_TOKEN", ""))
    p.add_argument("--magic", type=int, default=130013)
    p.add_argument("--history-days", type=int, default=365, help="closed trade history to backfill; 0 means all available")
    p.add_argument("--every", type=int, default=30)
    args = p.parse_args()
    global FEED_SSL_CONTEXT
    FEED_SSL_CONTEXT = ssl.create_default_context(cafile=args.feed_ca) if args.feed_ca else None
    if not args.feed_url or not args.feed_token:
        p.error("--feed-url and RR13_FEED_TOKEN are required")
    if args.follow_charts and (args.all_forex or args.symbols):
        p.error("--follow-charts cannot be combined with --all-forex or --symbols")
    if (args.follow_selection or args.follow_charts) and not args.selection_url:
        args.selection_url = args.feed_url.rsplit("/", 1)[0] + "/selection"
    # The MetaTrader5 package uses its auto-discovery mode when initialize() is
    # called without arguments. Passing path=None through the keyword can be
    # rejected by some package/terminal combinations as an invalid path.
    initialized = mt5.initialize(path=args.terminal) if args.terminal else mt5.initialize()
    if not initialized:
        sys.exit(f"MT5 initialize failed: {mt5.last_error()} (run this on the Windows terminal host)")
    symbols = symbols_for(args)
    if not symbols and not args.follow_charts:
        sys.exit("No symbols selected")
    timeframes = ("M15",) if args.follow_charts else TIMEFRAMES
    print(f"Bridge connected to MT5; chart symbols={len(symbols)}, timeframes={','.join(timeframes)}.")
    last_bar, sent = {}, {}
    backfilled = set()
    if symbols:
        backfill(symbols, args.feed_url, args.feed_token, args.history_bars, args.history_years, last_bar, timeframes)
        backfilled.update(symbols)
    elif args.follow_charts:
        print("Waiting for an RR13 EA to attach to a chart...")
    last_selection_check = time.monotonic()
    try:
        while True:
            if (args.follow_selection or args.follow_charts) and time.monotonic() - last_selection_check >= max(30, args.selection_refresh):
                last_selection_check = time.monotonic()
                try:
                    selected = fetch_selection(args.selection_url, args.feed_token)
                    new_symbols = [s for s in selected if s not in backfilled]
                    if new_symbols:
                        print(f"EA chart attached; backfilling {len(new_symbols)} chart symbol(s) for {args.history_years:g} years.")
                        backfill(new_symbols, args.feed_url, args.feed_token, args.history_bars, args.history_years, last_bar, timeframes)
                        backfilled.update(new_symbols)
                    if selected != symbols:
                        symbols = selected
                        print(f"Active chart list updated; syncing {len(symbols)} attached chart symbol(s).")
                except Exception as exc:
                    print(f"Pair selection refresh failed; keeping {len(symbols)} current pair(s): {exc}")
            if symbols:
                sync_new_bars(symbols, args.feed_url, args.feed_token, last_bar, timeframes)
                sync_trades(args, sent)
            time.sleep(max(5, args.every))
    except KeyboardInterrupt:
        print("Bridge stopped by user.")
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
