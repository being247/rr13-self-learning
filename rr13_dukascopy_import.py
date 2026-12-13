#!/usr/bin/env python3
"""Download two years of Dukascopy reference prices and store them separately.

Requires Node.js 20+ and the pinned dukascopy-node CLI in package.json. The
importer never writes provider prices into the broker ``bars`` table. For
tick-only instruments it aggregates observed bid and ask ticks into M1 candles;
it does not invent empty minutes or fill market closures.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from rr13_market_intelligence import TIMEFRAME_MINUTES, aggregate_observed_bars, validate_bars

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config" / "instruments.json").read_text(encoding="utf-8"))
PROVIDER = "dukascopy"
VERSION = "dukascopy-node@1.52.0"
TIMEFRAMES = list(TIMEFRAME_MINUTES)
BATCH_SIZE = 4000
TICK_BATCH_SIZE = 1000


def month_ranges(start: date, end: date):
    cursor = date(start.year, start.month, 1)
    while cursor < end:
        next_month = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        yield cursor, min(next_month, end)
        cursor = next_month


def years_ago(end: date, years: int) -> date:
    """Subtract full calendar years safely, including leap-day runs."""
    target_year = end.year - years
    return date(target_year, end.month, min(end.day, monthrange(target_year, end.month)[1]))


def api_root_from_feed_url(feed_url: str) -> str:
    """Convert RR13_FEED_URL (/api/bars) to the host root for sibling APIs."""
    value = feed_url.rstrip("/")
    return value[:-len("/api/bars")] if value.endswith("/api/bars") else value


def run_download(instrument: str, timeframe: str, price_side: str, start: date, end: date,
                 output: Path, cache: Path, node_bin: str) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    name = f"{instrument}-{timeframe}-{price_side}-{start:%Y%m%d}-{end:%Y%m%d}"
    target = output / f"{name}.csv"
    command = [node_bin, "--yes", f"dukascopy-node@1.52.0", "-i", instrument,
               "-from", start.isoformat(), "-to", end.isoformat(), "-t", timeframe,
               "-p", price_side, "-v", "-vu", "units", "-f", "csv", "-dir", str(output), "-fn", name,
               "--cache", "--cache-path", str(cache), "--retries", "3"]
    if timeframe == "tick":
        # Gentle pacing for multi-year tick downloads reduces 429 responses.
        command.extend(["--batch-size", "5", "--batch-pause", "2000"])
    if not target.exists():
        print("Downloading", " ".join(command), flush=True)
        subprocess.run(command, check=True)
    if not target.is_file():
        raise RuntimeError(f"Dukascopy CLI completed but expected CSV is missing: {target}")
    return target


def _read_candles(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    names = {str(c).strip().lower(): c for c in frame.columns}
    required = {"timestamp", "open", "high", "low", "close"}
    if not required.issubset(names):
        raise ValueError(f"Unexpected candle CSV columns in {path}: {list(frame.columns)}")
    frame = frame.rename(columns={names[k]: k for k in required})
    frame["time"] = pd.to_datetime(frame.pop("timestamp"), unit="ms", utc=True)
    if "volume" in names:
        frame["volume"] = pd.to_numeric(frame[names["volume"]], errors="coerce")
    return frame[[c for c in ("time", "open", "high", "low", "close", "volume") if c in frame]]


def _read_ticks_to_minutes(paths: list[Path], price_side: str) -> pd.DataFrame:
    """Stream chronological ticks into OHLC by observed minute."""
    price_col = "bidPrice" if price_side == "bid" else "askPrice"
    vol_col = "bidVolume" if price_side == "bid" else "askVolume"
    rows: list[dict] = []
    current_minute = None
    current = None
    for path in paths:
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "timestamp" not in reader.fieldnames or price_col not in reader.fieldnames:
                raise ValueError(f"Unexpected tick CSV columns in {path}: {reader.fieldnames}")
            for row in reader:
                try:
                    ts_ms = int(float(row["timestamp"]))
                    price = float(row[price_col])
                    volume = float(row.get(vol_col) or 0)
                except (ValueError, TypeError):
                    continue
                if price <= 0:
                    continue
                minute = (ts_ms // 60000) * 60000
                if minute != current_minute:
                    if current is not None:
                        rows.append(current)
                    current_minute = minute
                    current = {"time": pd.to_datetime(minute, unit="ms", utc=True), "open": price,
                               "high": price, "low": price, "close": price, "volume": volume}
                else:
                    current["high"] = max(current["high"], price)
                    current["low"] = min(current["low"], price)
                    current["close"] = price
                    current["volume"] += volume
    if current is not None:
        rows.append(current)
    return pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])


def _upload(url: str, token: str, instrument: str, mapped_symbol: str, timeframe: str,
            side: str, frame: pd.DataFrame, metadata: dict, version: str) -> int:
    if frame.empty:
        return 0
    clean = frame.copy()
    clean["time"] = pd.to_datetime(clean["time"], utc=True)
    # Ordered unique timestamps retain source integrity and provide stable upserts.
    clean = clean.sort_values("time").drop_duplicates("time", keep="last")
    quality = validate_bars(clean, timeframe)
    if not quality["valid_rows"]:
        raise ValueError(f"No valid {instrument} {timeframe} {side} bars")
    sent = 0
    for offset in range(0, len(clean), BATCH_SIZE):
        subset = clean.iloc[offset:offset + BATCH_SIZE]
        bars = []
        for row in subset.itertuples(index=False):
            item = {"time": int(pd.Timestamp(row.time).timestamp()), "open": float(row.open),
                    "high": float(row.high), "low": float(row.low), "close": float(row.close)}
            if hasattr(row, "volume") and pd.notna(row.volume):
                item["volume"] = float(row.volume)
            bars.append(item)
        payload = {"provider": PROVIDER, "instrument": instrument, "mapped_symbol": mapped_symbol,
                   "timeframe": timeframe, "price_side": side, "data_version": version,
                   "metadata": metadata, "quality": quality, "bars": bars}
        request = urllib.request.Request(url, data=json.dumps(payload, separators=(",", ":")).encode(),
                                         method="POST", headers={"Authorization": "Bearer " + token,
                                         "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=45) as response:
            if response.status not in (200, 202):
                raise RuntimeError(f"Market API returned HTTP {response.status}")
        sent += len(bars)
    return sent


def _upload_ticks(url: str, token: str, instrument: str, mapped_symbol: str,
                  files: list[Path], metadata: dict, version: str) -> int:
    """Stream raw bid/ask ticks to the API in bounded batches."""
    sent = 0
    batch: list[dict] = []

    def flush() -> None:
        nonlocal sent, batch
        if not batch:
            return
        payload = {"provider": PROVIDER, "instrument": instrument, "mapped_symbol": mapped_symbol,
                   "data_version": version, "metadata": metadata, "ticks": batch}
        request = urllib.request.Request(url.rstrip("/") + "/api/external-ticks",
                                         data=json.dumps(payload, separators=(",", ":")).encode(),
                                         method="POST", headers={"Authorization": "Bearer " + token,
                                         "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=45) as response:
            if response.status not in (200, 202):
                raise RuntimeError(f"Tick API returned HTTP {response.status}")
        sent += len(batch)
        batch = []

    for path in files:
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = {"timestamp", "bidPrice", "askPrice"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError(f"Unexpected tick CSV columns in {path}: {reader.fieldnames}")
            for row in reader:
                try:
                    item = {"time_ms": int(float(row["timestamp"])),
                            "bid_price": float(row["bidPrice"]),
                            "ask_price": float(row["askPrice"])}
                    if row.get("bidVolume") not in (None, ""):
                        item["bid_volume"] = float(row["bidVolume"])
                    if row.get("askVolume") not in (None, ""):
                        item["ask_volume"] = float(row["askVolume"])
                except (ValueError, TypeError):
                    continue
                if item["time_ms"] <= 0 or item["bid_price"] <= 0 or item["ask_price"] <= 0:
                    continue
                batch.append(item)
                if len(batch) >= TICK_BATCH_SIZE:
                    flush()
        print(f"Read raw ticks from {path.name}; total accepted so far: {sent + len(batch)}", flush=True)
    flush()
    return sent


def import_one(canonical: str, start: date, output: Path, cache: Path, api: str,
               token: str, node_bin: str, include_raw_ticks: bool = False):
    config = CONFIG["instruments"][canonical]
    instrument = config["dukascopy_id"]
    source_mode = config["dukascopy_source_mode"]
    end = datetime.now(timezone.utc).date()
    version = f"{VERSION}:{start:%Y%m%d}-{end:%Y%m%d}"
    metadata = {"provider_instrument": instrument, "provider_version": VERSION,
                "source_mode": source_mode, "source_timezone": "UTC",
                "volume_units": "units",
                "external_use": config["external_use"], "instrument_notes": config["notes"],
                "requested_from": start.isoformat(), "requested_to_exclusive": end.isoformat()}

    sides = {"bid": [], "ask": []}
    periods = list(month_ranges(start, end))
    tick_files = []
    # Crypto instruments in this catalogue publish tick history rather than
    # M1 candles, so observed ticks are needed to build M1. For native-candle
    # instruments, do not download bulky ticks unless explicitly requested.
    if source_mode == "ticks_to_m1" or include_raw_ticks:
        for month_start, month_end in periods:
            # Tick CSV contains both bid and ask; -p is ignored for tick mode.
            tick_files.append(run_download(instrument, "tick", "bid", month_start, month_end,
                                           output, cache, node_bin))
        if include_raw_ticks:
            tick_count = _upload_ticks(api.rstrip("/"), token, instrument, canonical,
                                       tick_files, metadata, version)
            print(f"Stored {canonical} raw tick records: {tick_count}", flush=True)
    if source_mode == "ticks_to_m1":
        for side in ("bid", "ask"):
            sides[side] = _read_ticks_to_minutes(tick_files, side)
    else:
        for side in ("bid", "ask"):
            pieces = [ _read_candles(run_download(instrument, "m1", side, month_start, month_end,
                                                 output, cache, node_bin))
                       for month_start, month_end in periods ]
            sides[side] = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()

    api_root = api.rstrip("/")
    for side, m1 in sides.items():
        if m1.empty:
            print(f"No {side} M1 data returned for {canonical} ({instrument}).", flush=True)
            continue
        for timeframe in TIMEFRAMES:
            bars = m1 if timeframe == "M1" else aggregate_observed_bars(m1, "M1", timeframe)
            if bars.empty:
                continue
            sent = _upload(api_root + "/api/external-bars", token, instrument, canonical,
                           timeframe, side, bars, metadata, version)
            print(f"Stored {canonical} {timeframe} {side}: {sent} observed provider bars", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrument", choices=sorted(CONFIG["instruments"]), action="append",
                        help="canonical asset to import; repeat for multiple (default: all five)")
    parser.add_argument("--years", type=int, default=2, help="requested history span; default 2 years")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "dukascopy-raw")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "dukascopy-cache")
    parser.add_argument("--api", default=api_root_from_feed_url(os.environ.get("RR13_FEED_URL", "")),
                        help="Ubuntu feed API base URL")
    parser.add_argument("--token", default=os.environ.get("RR13_FEED_TOKEN", ""))
    parser.add_argument("--node-bin", default="npx", help="Node package runner; requires Node.js 20+")
    parser.add_argument("--include-raw-ticks", action="store_true",
                        help="also retain raw tick files and upload ticks when available; this requires much more disk space")
    args = parser.parse_args()
    if args.years < 2:
        parser.error("The project baseline requires at least two years; --years must be >= 2")
    if not args.api or not args.token:
        parser.error("Set RR13_FEED_URL and RR13_FEED_TOKEN or pass --api and --token")
    start = years_ago(datetime.now(timezone.utc).date(), args.years)
    selected = args.instrument or CONFIG["initial_instruments"]
    for canonical in selected:
        print(f"Importing {canonical}; external prices remain separate from Exness bars.", flush=True)
        try:
            import_one(canonical, start, args.output, args.cache, args.api, args.token,
                       args.node_bin, include_raw_ticks=args.include_raw_ticks)
        except (OSError, ValueError, subprocess.CalledProcessError, urllib.error.URLError) as exc:
            print(f"Import failed for {canonical}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
