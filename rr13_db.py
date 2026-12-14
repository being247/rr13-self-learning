"""Small dual-backend DB-API adapter for SQLite development and PostgreSQL.

Set RR13_DATABASE_URL to a PostgreSQL DSN in production. SQLite remains the
local-development default and existing SQLite databases are migrated in place.
The adapter intentionally supports only the SQL operations used by RR13.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(os.environ.get("RR13_MARKET_DB", "data/rr13_market.db"))


class HybridRow(dict):
    """Mapping row with sqlite-compatible integer indexing."""
    def __init__(self, columns: list[str], values: tuple[Any, ...]):
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else super().__getitem__(key)


def _hybrid_row(cursor, values):
    return HybridRow([col.name for col in cursor.description], values)


class Database:
    def __init__(self, raw, postgres: bool):
        self.raw = raw
        self.postgres = postgres

    @staticmethod
    def _pg_sql(sql: str) -> str:
        # Current project statements use positional ? parameters and REAL for
        # SQLite. Translate only those established forms for PostgreSQL.
        sql = sql.replace("?", "%s")
        sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\bINTEGER\b", "BIGINT", sql, flags=re.IGNORECASE)
        return sql

    def execute(self, sql: str, params=()):
        if self.postgres and sql.lstrip().upper().startswith("PRAGMA"):
            return _EmptyCursor()
        try:
            return self.raw.execute(self._pg_sql(sql) if self.postgres else sql, params)
        except Exception as exc:
            if self.postgres:
                raise sqlite3.OperationalError(str(exc)) from exc
            raise

    def executemany(self, sql: str, rows):
        try:
            return self.raw.executemany(self._pg_sql(sql) if self.postgres else sql, rows)
        except Exception as exc:
            if self.postgres:
                raise sqlite3.OperationalError(str(exc)) from exc
            raise

    def executescript(self, script: str):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def __enter__(self):
        self.raw.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            return self.raw.__exit__(exc_type, exc, tb)
        finally:
            self.raw.close()


class _EmptyCursor:
    rowcount = 0
    def fetchone(self):
        return None
    def fetchall(self):
        return []


def connect(db_path: str | Path | None = None, readonly: bool = False) -> Database:
    dsn = os.environ.get("RR13_DATABASE_URL", "").strip()
    if dsn:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("RR13_DATABASE_URL requires psycopg; install requirements.txt") from exc
        raw = psycopg.connect(dsn, row_factory=_hybrid_row)
        return Database(raw, True)
    path = Path(db_path) if db_path else DEFAULT_DB
    if readonly:
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        raw = sqlite3.connect(uri, uri=True, timeout=30)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(path, timeout=30)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA busy_timeout=30000")
    if not readonly:
        raw.execute("PRAGMA journal_mode=WAL")
    return Database(raw, False)


def ensure_schema(db: Database) -> None:
    """Create additive source, SMC, validation, and recovery tables."""
    db.executescript("""
      CREATE TABLE IF NOT EXISTS bars(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL,
        open DOUBLE PRECISION NOT NULL, high DOUBLE PRECISION NOT NULL,
        low DOUBLE PRECISION NOT NULL, close DOUBLE PRECISION NOT NULL,
        spread DOUBLE PRECISION NOT NULL DEFAULT 0, volume DOUBLE PRECISION,
        PRIMARY KEY(symbol,timeframe,time));
      CREATE TABLE IF NOT EXISTS rr13_scores(
        symbol TEXT NOT NULL, base_tf TEXT NOT NULL, payload TEXT NOT NULL,
        updated_utc INTEGER NOT NULL, PRIMARY KEY(symbol,base_tf));
      CREATE TABLE IF NOT EXISTS rr13_trades(
        symbol TEXT NOT NULL, trade_id TEXT NOT NULL, payload TEXT NOT NULL,
        opened_at TEXT NOT NULL, updated_utc INTEGER NOT NULL,
        PRIMARY KEY(symbol,trade_id));
      CREATE INDEX IF NOT EXISTS rr13_trades_opened_idx ON rr13_trades(opened_at);
      CREATE TABLE IF NOT EXISTS rr13_public_performance_snapshots(
        snapshot_utc BIGINT PRIMARY KEY, captured_utc BIGINT NOT NULL,
        closed_trades BIGINT NOT NULL, wins BIGINT NOT NULL,
        losses BIGINT NOT NULL, breakeven BIGINT NOT NULL,
        win_rate DOUBLE PRECISION);
      CREATE TABLE IF NOT EXISTS rr13_chart_registrations(
        symbol TEXT NOT NULL, base_tf TEXT NOT NULL, first_seen INTEGER NOT NULL,
        last_seen INTEGER NOT NULL, detached INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(symbol,base_tf));
      CREATE TABLE IF NOT EXISTS rr13_external_bars(
        provider TEXT NOT NULL, instrument TEXT NOT NULL, mapped_symbol TEXT NOT NULL,
        timeframe TEXT NOT NULL, price_side TEXT NOT NULL, time INTEGER NOT NULL,
        open DOUBLE PRECISION NOT NULL, high DOUBLE PRECISION NOT NULL,
        low DOUBLE PRECISION NOT NULL, close DOUBLE PRECISION NOT NULL,
        volume DOUBLE PRECISION, source_metadata TEXT NOT NULL,
        data_version TEXT NOT NULL, quality_score DOUBLE PRECISION NOT NULL DEFAULT 0,
        PRIMARY KEY(provider,instrument,timeframe,price_side,time,data_version));
      CREATE TABLE IF NOT EXISTS rr13_external_ticks(
        tick_id TEXT PRIMARY KEY, provider TEXT NOT NULL, instrument TEXT NOT NULL,
        mapped_symbol TEXT NOT NULL, time_ms BIGINT NOT NULL,
        bid_price DOUBLE PRECISION NOT NULL, ask_price DOUBLE PRECISION NOT NULL,
        bid_volume DOUBLE PRECISION, ask_volume DOUBLE PRECISION,
        source_metadata TEXT NOT NULL, data_version TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS rr13_external_ticks_lookup_idx
        ON rr13_external_ticks(provider,instrument,time_ms);
      CREATE TABLE IF NOT EXISTS rr13_broker_bar_versions(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL,
        version_hash TEXT NOT NULL, open DOUBLE PRECISION NOT NULL,
        high DOUBLE PRECISION NOT NULL, low DOUBLE PRECISION NOT NULL,
        close DOUBLE PRECISION NOT NULL, spread DOUBLE PRECISION NOT NULL,
        volume DOUBLE PRECISION, source_metadata TEXT NOT NULL,
        captured_utc INTEGER NOT NULL,
        PRIMARY KEY(symbol,timeframe,time,version_hash));
      CREATE TABLE IF NOT EXISTS rr13_instrument_specs(
        broker TEXT NOT NULL, broker_symbol TEXT NOT NULL, canonical_symbol TEXT NOT NULL,
        base_currency TEXT, quote_currency TEXT, contract_size DOUBLE PRECISION,
        tick_size DOUBLE PRECISION, tick_value DOUBLE PRECISION, volume_min DOUBLE PRECISION,
        volume_max DOUBLE PRECISION, volume_step DOUBLE PRECISION,
        metadata TEXT NOT NULL, updated_utc INTEGER NOT NULL,
        PRIMARY KEY(broker,broker_symbol));
      CREATE TABLE IF NOT EXISTS rr13_data_quality(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, source TEXT NOT NULL,
        checked_utc INTEGER NOT NULL, quality_score DOUBLE PRECISION NOT NULL,
        metrics TEXT NOT NULL, PRIMARY KEY(symbol,timeframe,source));
      CREATE TABLE IF NOT EXISTS rr13_data_discrepancies(
        id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        time INTEGER NOT NULL, field TEXT NOT NULL, broker_value DOUBLE PRECISION,
        external_value DOUBLE PRECISION, difference DOUBLE PRECISION,
        status TEXT NOT NULL, details TEXT NOT NULL, created_utc INTEGER NOT NULL,
        UNIQUE(symbol,timeframe,time,field));
      CREATE TABLE IF NOT EXISTS rr13_smc_events(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, source TEXT NOT NULL,
        time INTEGER NOT NULL, event_kind TEXT NOT NULL, direction INTEGER NOT NULL,
        level DOUBLE PRECISION, details TEXT NOT NULL,
        PRIMARY KEY(symbol,timeframe,source,time,event_kind,direction));
      CREATE TABLE IF NOT EXISTS rr13_smc_event_records(
        event_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        source_version TEXT NOT NULL, source TEXT NOT NULL, time INTEGER NOT NULL,
        event_kind TEXT NOT NULL, direction INTEGER NOT NULL,
        level DOUBLE PRECISION, details TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS rr13_smc_event_records_lookup_idx
        ON rr13_smc_event_records(symbol,timeframe,source_version);
      CREATE TABLE IF NOT EXISTS rr13_smc_results_v2(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, config TEXT NOT NULL,
        metrics TEXT NOT NULL, ready INTEGER NOT NULL, latest_bar INTEGER NOT NULL,
        trained_utc INTEGER NOT NULL, PRIMARY KEY(symbol,timeframe));
      CREATE TABLE IF NOT EXISTS rr13_setups(
        setup_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        source TEXT NOT NULL, direction INTEGER NOT NULL, created_utc INTEGER NOT NULL,
        entry DOUBLE PRECISION, stop_loss DOUBLE PRECISION, take_profit DOUBLE PRECISION,
        score DOUBLE PRECISION NOT NULL, accepted INTEGER NOT NULL,
        reasons TEXT NOT NULL, status TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS rr13_backtest_runs(
        run_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        dataset_source TEXT NOT NULL, dataset_version TEXT NOT NULL,
        segment TEXT NOT NULL, started_utc INTEGER NOT NULL, completed_utc INTEGER,
        metrics TEXT NOT NULL, status TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS rr13_learning_statistics(
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, regime TEXT NOT NULL,
        setup_kind TEXT NOT NULL, sample_count INTEGER NOT NULL,
        win_rate DOUBLE PRECISION NOT NULL, expectancy_r DOUBLE PRECISION NOT NULL,
        drawdown_r DOUBLE PRECISION NOT NULL, updated_utc INTEGER NOT NULL,
        PRIMARY KEY(symbol,timeframe,regime,setup_kind));
      CREATE TABLE IF NOT EXISTS rr13_execution_records(
        ticket TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        action TEXT NOT NULL, request TEXT NOT NULL, broker_response TEXT NOT NULL,
        status TEXT NOT NULL, created_utc INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS rr13_dual_strategy_snapshots(
        snapshot_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, captured_utc INTEGER NOT NULL,
        strategy_version TEXT NOT NULL, data_versions TEXT NOT NULL, payload TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS rr13_dual_strategy_latest_idx
        ON rr13_dual_strategy_snapshots(symbol,captured_utc DESC);
      CREATE TABLE IF NOT EXISTS rr13_strategy_validation_runs(
        validation_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        strategy_combo TEXT NOT NULL, dataset_version TEXT NOT NULL, split_manifest TEXT NOT NULL,
        metrics TEXT NOT NULL, frozen_oos INTEGER NOT NULL, completed_utc INTEGER NOT NULL);
    """)
    if db.postgres:
        db.execute("ALTER TABLE bars ADD COLUMN IF NOT EXISTS volume DOUBLE PRECISION")
    else:
        bar_columns = {row[1] for row in db.execute("PRAGMA table_info(bars)")}
        if "volume" not in bar_columns:
            db.execute("ALTER TABLE bars ADD COLUMN volume REAL")
