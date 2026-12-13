#!/usr/bin/env python3
"""Authenticated MT5 candle receiver for the Ubuntu RR13 worker."""
from __future__ import annotations

import hmac
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from rr13_db import connect as db_connect, ensure_schema

TF_NAMES = {"M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15",
            "M20", "M30", "H1", "H2", "H3", "H4", "H6", "H8", "H12",
            "D1", "W1", "MN1"}
DB_PATH = Path(os.environ.get("RR13_MARKET_DB", "data/rr13_market.db"))
SELECTION_PATH = Path(os.environ.get("RR13_SELECTION_FILE", "rr13_pair_selection.json"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="RR13 Market Feed", docs_url=None, redoc_url=None, openapi_url=None)


class Bar(BaseModel):
    time: int = Field(gt=0)
    open: float
    high: float
    low: float
    close: float
    spread: float = Field(default=0, ge=0)
    volume: float | None = Field(default=None, ge=0)
    volume_basis: str = "tick_volume"


class BarBatch(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    timeframe: str
    bars: list[Bar] = Field(min_length=1, max_length=5000)


class ExternalBar(BaseModel):
    time: int = Field(gt=0)
    open: float
    high: float
    low: float
    close: float
    volume: float | None = Field(default=None, ge=0)


class ExternalBarBatch(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    instrument: str = Field(min_length=1, max_length=32)
    mapped_symbol: str = Field(min_length=1, max_length=32)
    timeframe: str
    price_side: str
    data_version: str = Field(min_length=1, max_length=64)
    metadata: dict = Field(default_factory=dict)
    quality: dict = Field(default_factory=dict)
    bars: list[ExternalBar] = Field(min_length=1, max_length=5000)


class ExternalTick(BaseModel):
    time_ms: int = Field(gt=0)
    bid_price: float = Field(gt=0)
    ask_price: float = Field(gt=0)
    bid_volume: float | None = Field(default=None, ge=0)
    ask_volume: float | None = Field(default=None, ge=0)


class ExternalTickBatch(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    instrument: str = Field(min_length=1, max_length=32)
    mapped_symbol: str = Field(min_length=1, max_length=32)
    data_version: str = Field(min_length=1, max_length=64)
    metadata: dict = Field(default_factory=dict)
    ticks: list[ExternalTick] = Field(min_length=1, max_length=5000)


class InstrumentSpec(BaseModel):
    broker: str = "Exness"
    broker_symbol: str = Field(min_length=1, max_length=32)
    canonical_symbol: str = Field(min_length=1, max_length=32)
    base_currency: str = ""
    quote_currency: str = ""
    contract_size: float | None = Field(default=None, gt=0)
    tick_size: float | None = Field(default=None, gt=0)
    tick_value: float | None = Field(default=None, gt=0)
    volume_min: float | None = Field(default=None, gt=0)
    volume_max: float | None = Field(default=None, gt=0)
    volume_step: float | None = Field(default=None, gt=0)
    metadata: dict = Field(default_factory=dict)


def connect() -> sqlite3.Connection:
    db = db_connect(DB_PATH)
    ensure_schema(db)
    db.execute(
        "CREATE TABLE IF NOT EXISTS bars ("
        "symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL, "
        "open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, "
        "spread REAL NOT NULL DEFAULT 0, "
        "PRIMARY KEY(symbol,timeframe,time))"
    )
    if db.postgres:
        db.execute("ALTER TABLE bars ADD COLUMN IF NOT EXISTS spread DOUBLE PRECISION NOT NULL DEFAULT 0")
        db.execute("ALTER TABLE bars ADD COLUMN IF NOT EXISTS volume DOUBLE PRECISION")
    else:
        bar_columns = {row[1] for row in db.execute("PRAGMA table_info(bars)")}
        if "spread" not in bar_columns:
            db.execute("ALTER TABLE bars ADD COLUMN spread REAL NOT NULL DEFAULT 0")
        if "volume" not in bar_columns:
            db.execute("ALTER TABLE bars ADD COLUMN volume REAL")
    return db


def authorize(value: str | None) -> None:
    token = os.environ.get("RR13_FEED_TOKEN", "")
    if not token:
        raise HTTPException(status_code=503, detail="Market feed is not configured")
    supplied = value.removeprefix("Bearer ") if value else ""
    if not hmac.compare_digest(supplied, token):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health")
def health():
    return {"ok": True, "service": "rr13-market-feed"}


@app.post("/api/bars")
def ingest_bars(batch: BarBatch, authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    if not re.fullmatch(r"[A-Za-z0-9._#-]+", batch.symbol):
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if batch.timeframe not in TF_NAMES:
        raise HTTPException(status_code=400, detail="Unsupported timeframe")
    rows = []
    versions = []
    for bar in batch.bars:
        prices = (bar.open, bar.high, bar.low, bar.close, bar.spread)
        if not all(math.isfinite(value) for value in prices) or (bar.volume is not None and not math.isfinite(bar.volume)) or bar.spread < 0 or bar.volume is not None and bar.volume < 0 or bar.volume_basis not in {"tick_volume", "real_volume", "unknown"} or bar.high < max(bar.open, bar.close, bar.low) or bar.low > min(bar.open, bar.close, bar.high):
            raise HTTPException(status_code=400, detail="Invalid OHLC bar")
        rows.append((batch.symbol, batch.timeframe, bar.time, bar.open, bar.high, bar.low, bar.close, bar.spread, bar.volume))
        canonical = json.dumps([bar.open, bar.high, bar.low, bar.close, bar.spread],
                               separators=(",", ":"), allow_nan=False)
        versions.append((batch.symbol, batch.timeframe, bar.time,
                         hashlib.sha256(canonical.encode("ascii")).hexdigest(),
                         bar.open, bar.high, bar.low, bar.close, bar.spread, bar.volume,
                         json.dumps({"broker": "Exness", "feed": "MT5", "volume_basis": bar.volume_basis}, separators=(",", ":")),
                         int(time.time())))
    try:
        with connect() as db:
            db.executemany(
                "INSERT INTO rr13_broker_bar_versions(symbol,timeframe,time,version_hash,open,high,low,close,spread,volume,source_metadata,captured_utc) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,timeframe,time,version_hash) DO NOTHING",
                versions,
            )
            db.executemany(
            "INSERT INTO bars(symbol,timeframe,time,open,high,low,close,spread,volume) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(symbol,timeframe,time) DO UPDATE SET "
            "open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,spread=excluded.spread,volume=excluded.volume",
                rows,
            )
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Market cache write failed") from exc
    return {"ok": True, "symbol": batch.symbol, "timeframe": batch.timeframe, "received": len(rows)}


@app.post("/api/external-bars")
def ingest_external_bars(batch: ExternalBarBatch, authorization: Annotated[str | None, Header()] = None):
    """Store outside-provider prices separately from the Exness MT5 feed."""
    authorize(authorization)
    if batch.timeframe not in TF_NAMES or batch.price_side not in {"bid", "ask", "mid", "tick"}:
        raise HTTPException(status_code=400, detail="Invalid provider timeframe or price side")
    if not all(re.fullmatch(r"[A-Za-z0-9._#-]{1,32}", value)
               for value in (batch.provider, batch.instrument, batch.mapped_symbol)):
        raise HTTPException(status_code=400, detail="Invalid provider instrument")
    rows = []
    for bar in batch.bars:
        prices = (bar.open, bar.high, bar.low, bar.close)
        if not all(math.isfinite(value) for value in prices) or (bar.volume is not None and not math.isfinite(bar.volume)) or bar.high < max(bar.open, bar.close, bar.low) or bar.low > min(bar.open, bar.close, bar.high):
            raise HTTPException(status_code=400, detail="Invalid provider OHLC bar")
        rows.append((batch.provider, batch.instrument, batch.mapped_symbol, batch.timeframe,
                     batch.price_side, bar.time, bar.open, bar.high, bar.low, bar.close,
                     bar.volume, json.dumps(batch.metadata, separators=(",", ":")), batch.data_version,
                     float(batch.quality.get("quality_score", 0))))
    with connect() as db:
        db.executemany(
            "INSERT INTO rr13_external_bars(provider,instrument,mapped_symbol,timeframe,price_side,time,open,high,low,close,volume,source_metadata,data_version,quality_score) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(provider,instrument,timeframe,price_side,time,data_version) DO UPDATE SET "
            "mapped_symbol=excluded.mapped_symbol,open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,source_metadata=excluded.source_metadata,quality_score=excluded.quality_score",
            rows,
        )
        db.execute("INSERT INTO rr13_data_quality(symbol,timeframe,source,checked_utc,quality_score,metrics) VALUES(?,?,?,?,?,?) "
                   "ON CONFLICT(symbol,timeframe,source) DO UPDATE SET checked_utc=excluded.checked_utc,quality_score=excluded.quality_score,metrics=excluded.metrics",
                   (batch.mapped_symbol, batch.timeframe, batch.provider, int(time.time()),
                    float(batch.quality.get("quality_score", 0)), json.dumps(batch.quality, separators=(",", ":"))))
    return {"ok": True, "provider": batch.provider, "instrument": batch.instrument,
            "symbol": batch.mapped_symbol, "timeframe": batch.timeframe, "received": len(rows)}


@app.post("/api/external-ticks")
def ingest_external_ticks(batch: ExternalTickBatch, authorization: Annotated[str | None, Header()] = None):
    """Persist raw reference ticks with bid/ask and millisecond timestamps."""
    authorize(authorization)
    if not all(re.fullmatch(r"[A-Za-z0-9._#-]{1,32}", value)
               for value in (batch.provider, batch.instrument, batch.mapped_symbol)):
        raise HTTPException(status_code=400, detail="Invalid provider instrument")
    metadata = json.dumps(batch.metadata, separators=(",", ":"))
    rows = []
    for tick in batch.ticks:
        values = (tick.bid_price, tick.ask_price)
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise HTTPException(status_code=400, detail="Invalid provider tick prices")
        if tick.bid_volume is not None and (not math.isfinite(tick.bid_volume) or tick.bid_volume < 0):
            raise HTTPException(status_code=400, detail="Invalid provider bid volume")
        if tick.ask_volume is not None and (not math.isfinite(tick.ask_volume) or tick.ask_volume < 0):
            raise HTTPException(status_code=400, detail="Invalid provider ask volume")
        fingerprint = json.dumps([batch.provider, batch.instrument, tick.time_ms,
                                  tick.bid_price, tick.ask_price, tick.bid_volume,
                                  tick.ask_volume, batch.data_version], separators=(",", ":"))
        tick_id = hashlib.sha256(fingerprint.encode("ascii")).hexdigest()
        rows.append((tick_id, batch.provider, batch.instrument, batch.mapped_symbol,
                     tick.time_ms, tick.bid_price, tick.ask_price, tick.bid_volume,
                     tick.ask_volume, metadata, batch.data_version))
    with connect() as db:
        db.executemany(
            "INSERT INTO rr13_external_ticks(tick_id,provider,instrument,mapped_symbol,time_ms,bid_price,ask_price,bid_volume,ask_volume,source_metadata,data_version) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(tick_id) DO NOTHING", rows)
    return {"ok": True, "provider": batch.provider, "instrument": batch.instrument,
            "symbol": batch.mapped_symbol, "received": len(rows)}


@app.post("/api/instruments/spec")
def save_instrument_spec(spec: InstrumentSpec, authorization: Annotated[str | None, Header()] = None):
    """Persist broker-specific contract settings; never infer them from a name."""
    authorize(authorization)
    now = int(time.time())
    with connect() as db:
        db.execute("INSERT INTO rr13_instrument_specs(broker,broker_symbol,canonical_symbol,base_currency,quote_currency,contract_size,tick_size,tick_value,volume_min,volume_max,volume_step,metadata,updated_utc) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(broker,broker_symbol) DO UPDATE SET canonical_symbol=excluded.canonical_symbol,base_currency=excluded.base_currency,quote_currency=excluded.quote_currency,contract_size=excluded.contract_size,tick_size=excluded.tick_size,tick_value=excluded.tick_value,volume_min=excluded.volume_min,volume_max=excluded.volume_max,volume_step=excluded.volume_step,metadata=excluded.metadata,updated_utc=excluded.updated_utc",
                   (spec.broker, spec.broker_symbol, spec.canonical_symbol, spec.base_currency, spec.quote_currency,
                    spec.contract_size, spec.tick_size, spec.tick_value, spec.volume_min, spec.volume_max,
                    spec.volume_step, json.dumps(spec.metadata, separators=(",", ":")), now))
    return {"ok": True, "broker_symbol": spec.broker_symbol, "canonical_symbol": spec.canonical_symbol}


@app.get("/api/status")
def status(authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    try:
        with connect() as db:
            symbols, bars = db.execute("SELECT COUNT(DISTINCT symbol),COUNT(*) FROM bars").fetchone()
            newest = db.execute("SELECT MAX(time) FROM bars").fetchone()[0]
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Market cache unavailable") from exc
    return {"ok": True, "symbols": symbols, "bars": bars, "latest_bar_utc": newest}


@app.get("/api/selection")
def selection(authorization: Annotated[str | None, Header()] = None):
    """Return only symbols whose EA has recently registered an attached chart."""
    authorize(authorization)
    try:
        now = int(time.time())
        with connect() as db:
            rows = db.execute(
                "SELECT symbol,MAX(last_seen) FROM rr13_chart_registrations "
                "WHERE detached=0 AND last_seen>=? GROUP BY symbol ORDER BY symbol",
                (now - 180,),
            ).fetchall()
        symbols = sorted({row[0] for row in rows if re.fullmatch(r"[A-Za-z0-9._#-]{1,32}", row[0])})
        updated = max((int(row[1]) for row in rows), default=None)
        return {"selected_symbols": symbols, "updated_utc": updated}
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Pair selection unavailable") from exc
