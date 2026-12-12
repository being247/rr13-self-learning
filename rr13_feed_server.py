#!/usr/bin/env python3
"""Authenticated MT5 candle receiver for the Ubuntu RR13 worker."""
from __future__ import annotations

import hmac
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

TF_NAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1"}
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


class BarBatch(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    timeframe: str
    bars: list[Bar] = Field(min_length=1, max_length=5000)


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(
        "CREATE TABLE IF NOT EXISTS bars ("
        "symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL, "
        "open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, "
        "spread REAL NOT NULL DEFAULT 0, "
        "PRIMARY KEY(symbol,timeframe,time))"
    )
    bar_columns = {row[1] for row in db.execute("PRAGMA table_info(bars)")}
    if "spread" not in bar_columns:
        db.execute("ALTER TABLE bars ADD COLUMN spread REAL NOT NULL DEFAULT 0")
    db.execute(
        "CREATE TABLE IF NOT EXISTS rr13_chart_requests ("
        "symbol TEXT PRIMARY KEY, base_tf TEXT NOT NULL, first_seen INTEGER NOT NULL, "
        "last_seen INTEGER NOT NULL, detached INTEGER NOT NULL DEFAULT 0)"
    )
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
    for bar in batch.bars:
        if bar.high < max(bar.open, bar.close, bar.low) or bar.low > min(bar.open, bar.close, bar.high):
            raise HTTPException(status_code=400, detail="Invalid OHLC bar")
        rows.append((batch.symbol, batch.timeframe, bar.time, bar.open, bar.high, bar.low, bar.close, bar.spread))
    try:
        with connect() as db:
            db.executemany(
                "INSERT INTO bars(symbol,timeframe,time,open,high,low,close,spread) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(symbol,timeframe,time) DO UPDATE SET "
                "open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,spread=excluded.spread",
                rows,
            )
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Market cache write failed") from exc
    return {"ok": True, "symbol": batch.symbol, "timeframe": batch.timeframe, "received": len(rows)}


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
                "SELECT symbol,MAX(last_seen) FROM rr13_chart_requests "
                "WHERE detached=0 AND last_seen>=? GROUP BY symbol ORDER BY symbol",
                (now - 180,),
            ).fetchall()
        symbols = sorted({row[0] for row in rows if re.fullmatch(r"[A-Za-z0-9._#-]{1,32}", row[0])})
        updated = max((int(row[1]) for row in rows), default=None)
        return {"selected_symbols": symbols, "updated_utc": updated}
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Pair selection unavailable") from exc

