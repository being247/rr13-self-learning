#!/usr/bin/env python3
"""Compare Exness MT5 bars with independent Dukascopy reference bars.

The tool records gaps and price differences as quarantined discrepancies. It
does not copy or merge provider prices into the execution-history table.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time

from rr13_db import connect, ensure_schema
from rr13_instruments import canonical_for_broker_symbol
from rr13_market_intelligence import TIMEFRAME_MINUTES


def reconcile_pair(broker_rows, external_rows, *, symbol: str, timeframe: str,
                   tolerance: float, provider: str = "dukascopy",
                   price_side: str = "bid") -> list[dict]:
    """Compare rows keyed by normalized UTC epoch seconds; return quarantine rows."""
    broker = {int(row[0]): tuple(float(v) for v in row[1:5]) for row in broker_rows}
    external = {int(row[0]): tuple(float(v) for v in row[1:5]) for row in external_rows}
    if not broker or not external:
        return []
    # Only compare the shared coverage interval. Provider listing dates or
    # broker history start dates must not create false gaps outside overlap.
    first, last = max(min(broker), min(external)), min(max(broker), max(external))
    if first > last:
        return []
    results = []
    fields = ("open", "high", "low", "close")
    for stamp in sorted(t for t in set(broker) | set(external) if first <= t <= last):
        if stamp not in broker or stamp not in external:
            missing = "external" if stamp not in external else "broker"
            field = f"{price_side}_missing_{missing}_candle"
            details = {"provider": provider, "symbol": symbol, "timeframe": timeframe,
                       "timestamp_utc": stamp, "source": missing, "price_side": price_side}
            results.append({"time": stamp, "field": field, "broker_value": None,
                            "external_value": None, "difference": None,
                            "status": "quarantined", "details": details})
            continue
        for field, bval, eval_ in zip(fields, broker[stamp], external[stamp]):
            difference = abs(bval - eval_)
            if difference > tolerance:
                details = {"provider": provider, "symbol": symbol, "timeframe": timeframe,
                           "timestamp_utc": stamp, "tolerance": tolerance,
                           "price_side": price_side,
                           "comparison_basis": "MT5 bid OHLC" if price_side == "bid" else "MT5 bid OHLC plus stored bar spread (approximate ask)",
                           "reason": "independent source discrepancy; contract/session compatibility not inferred"}
                results.append({"time": stamp, "field": f"{price_side}_{field}", "broker_value": bval,
                                "external_value": eval_, "difference": difference,
                                "status": "quarantined", "details": details})
    return results


def run(timeframe: str | None, symbol_filter: str | None, provider: str,
        tolerance_override: float | None, db_path: str | None = None) -> dict:
    with connect(db_path) as db:
        ensure_schema(db)
        broker_symbols = db.execute("SELECT DISTINCT symbol FROM bars" +
                                    (" WHERE timeframe=?" if timeframe else ""),
                                    (timeframe,) if timeframe else ()).fetchall()
        groups: dict[str, list[str]] = {}
        for item in broker_symbols:
            broker_symbol = str(item[0])
            canonical = canonical_for_broker_symbol(broker_symbol)
            if symbol_filter and canonical != symbol_filter:
                continue
            groups.setdefault(canonical, []).append(broker_symbol)
        total = 0
        comparisons = 0
        now = int(time.time())
        for canonical, actual_symbols in groups.items():
            frames = [timeframe] if timeframe else list(TIMEFRAME_MINUTES)
            for tf in frames:
                for broker_symbol in actual_symbols:
                    spec = db.execute("SELECT tick_size FROM rr13_instrument_specs WHERE broker_symbol=? ORDER BY updated_utc DESC LIMIT 1",
                                      (broker_symbol,)).fetchone()
                    tolerance = tolerance_override if tolerance_override is not None else (float(spec[0]) if spec and spec[0] else 0.0)
                    broker = db.execute("SELECT time,open,high,low,close,spread FROM bars WHERE symbol=? AND timeframe=? ORDER BY time",
                                        (broker_symbol, tf)).fetchall()
                    if not broker:
                        continue
                    external_groups = db.execute("SELECT DISTINCT instrument,price_side FROM rr13_external_bars WHERE provider=? AND mapped_symbol=? AND timeframe=?",
                                                 (provider, canonical, tf)).fetchall()
                    for external_id, side in external_groups:
                        if side not in ("bid", "ask"):
                            continue
                        if side == "ask":
                            # MqlRates provides bid OHLC and a bar spread field,
                            # not a complete historical ask candle. Preserve
                            # this as an explicitly approximate comparison.
                            if not any(float(row[5] or 0) > 0 for row in broker):
                                continue
                            side_broker = [(row[0], *(float(value) + float(row[5] or 0) for value in row[1:5]))
                                           for row in broker]
                        else:
                            side_broker = [tuple(row[:5]) for row in broker]
                        external = db.execute("SELECT time,open,high,low,close FROM rr13_external_bars WHERE provider=? AND instrument=? AND mapped_symbol=? AND timeframe=? AND price_side=? ORDER BY time",
                                              (provider, external_id, canonical, tf, side)).fetchall()
                        discrepancies = reconcile_pair(side_broker, external, symbol=canonical,
                                                       timeframe=tf, tolerance=tolerance,
                                                       provider=f"{provider}:{external_id}:{side}",
                                                       price_side=side)
                        comparisons += min(len(side_broker), len(external))
                        for item in discrepancies:
                            ident = hashlib.sha256(f"{canonical}|{tf}|{item['time']}|{item['field']}".encode()).hexdigest()
                            db.execute("INSERT INTO rr13_data_discrepancies(id,symbol,timeframe,time,field,broker_value,external_value,difference,status,details,created_utc) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                                       "ON CONFLICT(symbol,timeframe,time,field) DO UPDATE SET broker_value=excluded.broker_value,external_value=excluded.external_value,difference=excluded.difference,status=excluded.status,details=excluded.details,created_utc=excluded.created_utc",
                                       (ident, canonical, tf, item["time"], item["field"], item["broker_value"], item["external_value"], item["difference"], item["status"], json.dumps(item["details"], separators=(",", ":")), now))
                            total += 1
    return {"quarantined": total, "compared_rows": comparisons}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", help="canonical instrument, e.g. EURUSD")
    parser.add_argument("--timeframe", choices=TIMEFRAME_MINUTES)
    parser.add_argument("--provider", default="dukascopy")
    parser.add_argument("--tolerance", type=float, help="override tick-size tolerance; default uses captured broker spec, otherwise exact")
    parser.add_argument("--db-path", default=os.environ.get("RR13_MARKET_DB"))
    args = parser.parse_args()
    if args.tolerance is not None and args.tolerance < 0:
        parser.error("--tolerance must be non-negative")
    print(json.dumps(run(args.timeframe, args.symbol, args.provider, args.tolerance, args.db_path), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
