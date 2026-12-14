#!/usr/bin/env python3
"""Ubuntu-hosted RR13 website APIs and static dashboard."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from rr13_db import connect as db_connect, ensure_schema

DB_PATH = Path(os.environ.get("RR13_MARKET_DB", "/opt/rr13/data/rr13_market.db"))
SITE_DIR = Path(os.environ.get("RR13_SITE_DIR", "/opt/rr13/site"))
TIMEFRAMES = {"M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15",
              "M20", "M30", "H1", "H2", "H3", "H4", "H6", "H8", "H12",
              "D1", "W1", "MN1"}
SYMBOL_RE = re.compile(r"^[A-Za-z0-9._#-]{1,32}$")
TRADE_ID_RE = re.compile(r"^[A-Za-z0-9._#-]{1,64}$")
app = FastAPI(title="RR13", docs_url=None, redoc_url=None, openapi_url=None)
PUBLIC_PERFORMANCE_INTERVAL = 4 * 60 * 60


class Score(BaseModel):
    version: str = "RR13AI1"
    symbol: str = Field(min_length=1, max_length=32)
    base_tf: str
    generated_utc: int = Field(gt=0)
    bar_utc: int = Field(gt=0)
    p_long: float = Field(ge=0, le=1)
    p_short: float = Field(ge=0, le=1)
    thr_long: float = Field(ge=0, le=1)
    thr_short: float = Field(ge=0, le=1)
    smc_ready: bool = False
    smc_swing_len: int = Field(default=3, ge=1, le=20)
    smc_lookback: int = Field(default=120, ge=20, le=1000)
    smc_ob_max_age_bars: int = Field(default=30, ge=1, le=1000)
    smc_sl_buffer_atr: float = Field(default=0.2, ge=0, le=10)
    smc_max_sl_atr: float = Field(default=3.0, gt=0, le=20)
    smc_win_rate: float = Field(default=0, ge=0, le=100)
    smc_trades: int = Field(default=0, ge=0)


class ChartPing(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    base_tf: str = "M15"


def connect() -> sqlite3.Connection:
    db = db_connect(DB_PATH)
    ensure_schema(db)
    return db


def env_token(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise HTTPException(status_code=503, detail=f"{name} is not configured")
    return value


def require_bearer(value: str | None, name: str) -> None:
    expected = env_token(name)
    supplied = value.removeprefix("Bearer ") if value else ""
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["X-Content-Type-Options"] = "nosniff"


def session_signature(expiry: int) -> str:
    secret = env_token("SESSION_SECRET").encode()
    return hmac.new(secret, f"rr13-session-v1:{expiry}".encode(), hashlib.sha256).hexdigest()


def has_session(request: Request) -> bool:
    raw = request.cookies.get("rr13_session", "")
    try:
        expiry_text, signature = raw.split(".", 1)
        expiry = int(expiry_text)
    except (ValueError, TypeError):
        return False
    return expiry > int(time.time()) and hmac.compare_digest(signature, session_signature(expiry))


def clean_trade(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid trade record")
    symbol = str(data.get("symbol", ""))
    trade_id = str(data.get("trade_id", ""))
    opened_at = str(data.get("opened_at", ""))
    if not SYMBOL_RE.fullmatch(symbol) or not TRADE_ID_RE.fullmatch(trade_id):
        raise HTTPException(status_code=400, detail="Invalid trade record")
    if data.get("direction") not in {"buy", "sell"} or data.get("status") not in {"open", "closed"}:
        raise HTTPException(status_code=400, detail="Invalid trade record")
    try:
        datetime.fromisoformat(opened_at.replace("Z", "+00:00"))
        volume = float(data["volume"])
        entry_price = float(data["entry_price"])
        pnl = float(data["pnl"])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(status_code=400, detail="Invalid trade record")
    if volume <= 0 or not all(map(lambda x: x == x and abs(x) != float("inf"), (volume, entry_price, pnl))):
        raise HTTPException(status_code=400, detail="Invalid trade record")
    timeframe = str(data.get("timeframe", "")).upper()[:8]
    if timeframe and timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Invalid trade timeframe")
    return {
        "trade_id": trade_id,
        "symbol": symbol,
        "strategy": str(data.get("strategy", "SMC"))[:48],
        "timeframe": timeframe,
        "direction": data["direction"],
        "status": data["status"],
        "opened_at": opened_at,
        "closed_at": data.get("closed_at"),
        "volume": volume,
        "entry_price": entry_price,
        "exit_price": data.get("exit_price"),
        "pnl": pnl,
        "currency": str(data.get("currency", ""))[:8],
        "close_reason": str(data.get("close_reason", ""))[:80],
        "stop_loss": data.get("stop_loss"),
        "take_profit": data.get("take_profit"),
        "updated_utc": str(data.get("updated_utc") or datetime.now(timezone.utc).isoformat()),
    }


@app.middleware("http")
async def set_no_store(request: Request, call_next):
    response = await call_next(request)
    no_store(response)
    return response


@app.get("/health")
def health():
    return {"ok": True, "service": "rr13-site"}


@app.api_route("/api/scores", methods=["GET", "POST"])
async def scores(request: Request, authorization: Annotated[str | None, Header()] = None):
    require_bearer(authorization, "RR13_SCORE_TOKEN")
    if request.method == "POST":
        try:
            score = Score.model_validate(await request.json())
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid score contract") from exc
        if score.version != "RR13AI1" or not SYMBOL_RE.fullmatch(score.symbol) or score.base_tf not in TIMEFRAMES:
            raise HTTPException(status_code=400, detail="Invalid score contract")
        payload = score.model_dump()
        with connect() as db:
            db.execute("INSERT INTO rr13_scores VALUES(?,?,?,?) ON CONFLICT(symbol,base_tf) DO UPDATE SET payload=excluded.payload,updated_utc=excluded.updated_utc",
                       (score.symbol, score.base_tf, json.dumps(payload, separators=(",", ":")), int(time.time())))
        return JSONResponse({"ok": True, "symbol": score.symbol, "base_tf": score.base_tf}, status_code=202)
    symbol = request.query_params.get("symbol", "")
    base_tf = request.query_params.get("base_tf", "")
    if not SYMBOL_RE.fullmatch(symbol) or base_tf not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail="symbol and base_tf are required")
    with connect() as db:
        row = db.execute("SELECT payload FROM rr13_scores WHERE symbol=? AND base_tf=?", (symbol, base_tf)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Score not found")
    return json.loads(row["payload"])


@app.api_route("/api/trades", methods=["GET", "POST"])
async def trades(request: Request, authorization: Annotated[str | None, Header()] = None):
    if request.method == "POST":
        require_bearer(authorization, "RR13_TRADE_TOKEN")
        try:
            record = clean_trade(await request.json())
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON") from exc
        with connect() as db:
            db.execute("INSERT INTO rr13_trades VALUES(?,?,?,?,?) ON CONFLICT(symbol,trade_id) DO UPDATE SET payload=excluded.payload,opened_at=excluded.opened_at,updated_utc=excluded.updated_utc",
                       (record["symbol"], record["trade_id"], json.dumps(record, separators=(",", ":")), record["opened_at"], int(time.time())))
        return JSONResponse({"ok": True, "trade_id": record["trade_id"]}, status_code=202)
    if not has_session(request):
        raise HTTPException(status_code=401, detail="Sign in to view trade performance")
    limit = min(200, max(1, int(request.query_params.get("limit", "100") or "100")))
    try:
        offset = max(0, int(request.query_params.get("cursor", "0") or "0"))
    except ValueError:
        offset = 0
    with connect() as db:
        rows = db.execute("SELECT payload FROM rr13_trades ORDER BY opened_at DESC,trade_id DESC LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
    has_more = len(rows) > limit
    records = [json.loads(row["payload"]) for row in rows[:limit]]
    return {"trades": records, "cursor": str(offset + limit) if has_more else None, "hasMore": has_more}


@app.get("/api/backtests")
def backtests(request: Request):
    """Return private, persisted walk-forward SMC holdout runs and simulated trades."""
    if not has_session(request):
        raise HTTPException(status_code=401, detail="Sign in to view backtested data")
    try:
        limit = min(100, max(1, int(request.query_params.get("limit", "20") or "20")))
        offset = max(0, int(request.query_params.get("cursor", "0") or "0"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid backtest page")
    symbol = request.query_params.get("symbol", "").strip()
    timeframe = request.query_params.get("timeframe", "").upper()
    if symbol and not SYMBOL_RE.fullmatch(symbol):
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if timeframe and timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Invalid timeframe")
    where, params = ["status='completed'"], []
    if symbol:
        where.append("symbol=?")
        params.append(symbol)
    if timeframe:
        where.append("timeframe=?")
        params.append(timeframe)
    clause = " AND ".join(where) + (
        " AND (dataset_source != 'previous_saved_summary' OR NOT EXISTS ("
        "SELECT 1 FROM rr13_backtest_runs actual "
        "WHERE actual.symbol=rr13_backtest_runs.symbol "
        "AND actual.timeframe=rr13_backtest_runs.timeframe "
        "AND actual.status='completed' "
        "AND actual.dataset_source='mt5_broker_bars'))"
    )
    with connect() as db:
        # Preserve the older latest-only reports so the page is useful before
        # this release has completed its first full backtest cycle.
        legacy_rows = db.execute(
            "SELECT symbol,timeframe,metrics,trained_utc FROM rr13_smc_results_v2"
        ).fetchall()
        for row in legacy_rows:
            key = hashlib.sha256(
                f"{row['symbol']}|{row['timeframe']}|{row['trained_utc']}".encode()
            ).hexdigest()
            db.execute(
                "INSERT INTO rr13_backtest_runs "
                "(run_id,symbol,timeframe,dataset_source,dataset_version,segment,started_utc,completed_utc,metrics,status) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO NOTHING",
                ("legacy-" + key, row["symbol"], row["timeframe"],
                 "previous_saved_summary", "summary_only", "holdout_summary_only",
                 int(row["trained_utc"]), int(row["trained_utc"]), row["metrics"], "completed"),
            )
        total_row = db.execute(f"SELECT COUNT(*) AS n FROM rr13_backtest_runs WHERE {clause}", params).fetchone()
        rows = db.execute(
            "SELECT run_id,symbol,timeframe,dataset_source,dataset_version,segment,started_utc,completed_utc,metrics,status "
            f"FROM rr13_backtest_runs WHERE {clause} ORDER BY completed_utc DESC,run_id DESC LIMIT ? OFFSET ?",
            [*params, limit + 1, offset],
        ).fetchall()
    has_more = len(rows) > limit
    results = []
    for row in rows[:limit]:
        try:
            metrics = json.loads(row["metrics"])
        except (TypeError, json.JSONDecodeError):
            metrics = {}
        all_setups = metrics.get("backtested_trades", [])
        if not isinstance(all_setups, list):
            all_setups = []
        shown_setups = all_setups[-12:]
        result = {
            "run_id": row["run_id"], "symbol": row["symbol"], "timeframe": row["timeframe"],
            "dataset_source": row["dataset_source"], "dataset_version": row["dataset_version"],
            "segment": row["segment"], "started_utc": int(row["started_utc"]),
            "completed_utc": int(row["completed_utc"] or row["started_utc"]),
            "status": row["status"],
            "ready": bool(metrics.get("ready", False)) and row["dataset_source"] == "mt5_broker_bars",
            "research_ready": bool(metrics.get("ready", False)),
            "history_years": metrics.get("history_years"), "bars": metrics.get("bars"),
            "analysis_mode": metrics.get("analysis_mode", "walk_forward"),
            "config": metrics.get("config", {}), "oos": metrics.get("oos", {}),
            "oos_long": metrics.get("oos_long", {}), "oos_short": metrics.get("oos_short", {}),
            "trades": shown_setups,
            "setups": shown_setups,
            "setup_logging_complete": int(metrics.get("setup_log_version", 0)) >= 1,
            "summary_only": row["dataset_version"] == "summary_only",
        }
        result["setup_count_logged"] = len(all_setups)
        result["trade_count_logged"] = sum(
            1 for item in all_setups
            if isinstance(item, dict) and item.get("status", item.get("outcome")) in {"win", "loss"}
        )
        result["setups_cursor"] = "12" if len(all_setups) > len(shown_setups) else None
        results.append(result)
    return {"results": results, "total": int(total_row["n"]),
            "cursor": str(offset + limit) if has_more else None, "hasMore": has_more}


@app.get("/api/backtests/{run_id}/setups")
def backtest_setup_page(run_id: str, request: Request):
    """Return older setup details in small authenticated batches."""
    if not has_session(request):
        raise HTTPException(status_code=401, detail="Sign in to view backtested data")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,96}", run_id):
        raise HTTPException(status_code=400, detail="Invalid backtest run")
    try:
        offset = max(0, int(request.query_params.get("cursor", "0") or "0"))
        limit = min(50, max(1, int(request.query_params.get("limit", "12") or "12")))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid setup page")
    with connect() as db:
        row = db.execute(
            "SELECT metrics FROM rr13_backtest_runs WHERE run_id=? AND status='completed'",
            (run_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Backtest run not found")
    try:
        metrics = json.loads(row["metrics"])
    except (TypeError, json.JSONDecodeError):
        metrics = {}
    setups = metrics.get("backtested_trades", [])
    if not isinstance(setups, list):
        setups = []
    end = max(0, len(setups) - offset)
    start = max(0, end - limit)
    batch = setups[start:end]
    next_cursor = str(offset + len(batch)) if start > 0 else None
    return {"run_id": run_id, "setups": batch, "total": len(setups),
            "cursor": next_cursor, "hasMore": start > 0}


@app.get("/api/dual-strategy")
def dual_strategy(request: Request):
    """Return private A+/SMC monitor snapshots; never exposes them publicly."""
    if not has_session(request):
        raise HTTPException(status_code=401, detail="Sign in to view dual-strategy intelligence")
    symbol = request.query_params.get("symbol", "").strip()
    timeframe = request.query_params.get("timeframe", "").upper()
    if symbol and not SYMBOL_RE.fullmatch(symbol):
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if timeframe and timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Invalid timeframe")
    try:
        limit = min(200, max(1, int(request.query_params.get("limit", "50") or "50")))
        offset = max(0, int(request.query_params.get("cursor", "0") or "0"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dual-strategy page")
    where, params = [], []
    if symbol:
        where.append("symbol=?")
        params.append(symbol)
    with connect() as db:
        if timeframe:
            if db.postgres:
                where.append("jsonb_exists(payload::jsonb -> 'timeframes', ?)")
                params.append(timeframe)
            else:
                where.append("json_extract(payload, ?) IS NOT NULL")
                params.append(f"$.timeframes.{timeframe}")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = int(db.execute(
            "SELECT COUNT(*) FROM rr13_dual_strategy_snapshots" + clause, params
        ).fetchone()[0])
        rows = db.execute(
            "SELECT snapshot_id,symbol,captured_utc,strategy_version,data_versions,payload "
            "FROM rr13_dual_strategy_snapshots" + clause +
            " ORDER BY captured_utc DESC,snapshot_id DESC LIMIT ? OFFSET ?",
            [*params, limit + 1, offset],
        ).fetchall()
    has_more = len(rows) > limit
    snapshots = []
    for row in rows[:limit]:
        try:
            payload = json.loads(row["payload"])
            versions = json.loads(row["data_versions"])
        except (TypeError, json.JSONDecodeError):
            continue
        snapshots.append({
            "snapshot_id": row["snapshot_id"], "symbol": row["symbol"],
            "captured_utc": int(row["captured_utc"]),
            "strategy_version": row["strategy_version"],
            "data_versions": versions, "analysis": payload,
        })
    return {"snapshots": snapshots, "total": total,
            "cursor": str(offset + limit) if has_more else None, "hasMore": has_more,
            "execution_enabled": False}


@app.get("/api/public-performance")
def public_performance():
    """Publish an anonymized, all-time trade snapshot, refreshed once per four-hour window."""
    now = int(time.time())
    snapshot_utc = now - (now % PUBLIC_PERFORMANCE_INTERVAL)
    history_floor = snapshot_utc - 180 * 24 * 60 * 60
    with connect() as db:
        latest = db.execute(
            "SELECT snapshot_utc FROM rr13_public_performance_snapshots ORDER BY snapshot_utc DESC LIMIT 1"
        ).fetchone()
        if not latest or int(latest["snapshot_utc"]) < snapshot_utc:
            counts = {"closed_trades": 0, "wins": 0, "losses": 0, "breakeven": 0}
            rows = db.execute("SELECT payload FROM rr13_trades").fetchall()
            for row in rows:
                try:
                    trade = json.loads(row["payload"])
                    if trade.get("status") != "closed":
                        continue
                    pnl = float(trade.get("pnl", 0))
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                counts["closed_trades"] += 1
                counts["wins" if pnl > 0 else "losses" if pnl < 0 else "breakeven"] += 1
            total = counts["closed_trades"]
            win_rate = round(counts["wins"] * 100.0 / total, 1) if total else None
            db.execute(
                "INSERT INTO rr13_public_performance_snapshots "
                "(snapshot_utc,captured_utc,closed_trades,wins,losses,breakeven,win_rate) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(snapshot_utc) DO NOTHING",
                (snapshot_utc, now, counts["closed_trades"], counts["wins"], counts["losses"],
                 counts["breakeven"], win_rate),
            )
            db.execute("DELETE FROM rr13_public_performance_snapshots WHERE snapshot_utc < ?", (history_floor,))
        snapshots = db.execute(
            "SELECT snapshot_utc,captured_utc,closed_trades,wins,losses,breakeven,win_rate "
            "FROM rr13_public_performance_snapshots WHERE snapshot_utc >= ? ORDER BY snapshot_utc",
            (history_floor,),
        ).fetchall()
    if not snapshots:
        return {"summary": None, "history": [], "next_update_utc": now + PUBLIC_PERFORMANCE_INTERVAL,
                "refresh_interval_seconds": PUBLIC_PERFORMANCE_INTERVAL}
    latest_snapshot = snapshots[-1]
    def public_row(row):
        return {
            "captured_utc": int(row["captured_utc"]),
            "closed_trades": int(row["closed_trades"]),
            "wins": int(row["wins"]),
            "losses": int(row["losses"]),
            "breakeven": int(row["breakeven"]),
            "win_rate": row["win_rate"],
        }
    return {
        "summary": public_row(latest_snapshot),
        "history": [
            {"snapshot_utc": int(row["snapshot_utc"]), "closed_trades": int(row["closed_trades"]),
             "win_rate": row["win_rate"]}
            for row in snapshots
        ],
        "next_update_utc": int(latest_snapshot["captured_utc"]) + PUBLIC_PERFORMANCE_INTERVAL,
        "refresh_interval_seconds": PUBLIC_PERFORMANCE_INTERVAL,
    }


@app.api_route("/api/session", methods=["GET", "POST", "DELETE"])
async def session(request: Request):
    if request.method == "GET":
        return {"authenticated": has_session(request)}
    if request.method == "DELETE":
        response = JSONResponse({"ok": True})
        response.delete_cookie("rr13_session", path="/")
        return response
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    supplied = str(body.get("password", "")) if isinstance(body, dict) else ""
    expected = env_token("DASHBOARD_PASSWORD")
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Password not accepted")
    expiry = int(time.time()) + 12 * 60 * 60
    response = JSONResponse({"authenticated": True})
    response.set_cookie("rr13_session", f"{expiry}.{session_signature(expiry)}", max_age=12 * 60 * 60,
                        httponly=True, secure=True, samesite="strict", path="/")
    return response


@app.post("/api/credentials")
async def credentials(request: Request):
    """Return copyable RR13 setup credentials only after session and password confirmation."""
    no_store_headers = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}
    if not has_session(request):
        raise HTTPException(status_code=401, detail="Sign in to the dashboard first")
    origin = request.headers.get("origin", "")
    allowed_origins = {
        "https://169-58-149-237.sslip.io",
        "https://rr13.online",
        "https://www.rr13.online",
    }
    if origin not in allowed_origins:
        raise HTTPException(status_code=403, detail="Open this page from an approved RR13 website origin")
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    supplied = str(body.get("password", "")) if isinstance(body, dict) else ""
    expected = env_token("DASHBOARD_PASSWORD")
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Password confirmation not accepted")
    keys = {
        "DASHBOARD_PASSWORD": expected,
        "RR13_FEED_TOKEN": os.environ.get("RR13_FEED_TOKEN", ""),
        "RR13_TRADE_TOKEN": os.environ.get("RR13_TRADE_TOKEN", ""),
        "RR13_CHART_TOKEN": os.environ.get("RR13_CHART_TOKEN", ""),
        "RR13_SCORE_TOKEN": os.environ.get("RR13_SCORE_TOKEN", ""),
    }
    urls = {
        "RR13_FEED_URL": "https://169-58-149-237.sslip.io/api/bars",
        "RR13_TRADES_URL": "https://169-58-149-237.sslip.io/api/trades",
        "RR13_CHART_API_URL": "https://169-58-149-237.sslip.io/api/charts/attach",
        "RR13_SCORE_API_URL": "https://169-58-149-237.sslip.io/api/scores",
    }
    return JSONResponse({"keys": keys, "urls": urls}, headers=no_store_headers)


@app.post("/api/charts/attach")
async def chart_attach(payload: ChartPing, authorization: Annotated[str | None, Header()] = None):
    require_bearer(authorization, "RR13_CHART_TOKEN")
    if not SYMBOL_RE.fullmatch(payload.symbol) or payload.base_tf not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Invalid chart request")
    now = int(time.time())
    with connect() as db:
        db.execute("INSERT INTO rr13_chart_registrations(symbol,base_tf,first_seen,last_seen,detached) VALUES(?,?,?,?,0) "
                   "ON CONFLICT(symbol,base_tf) DO UPDATE SET last_seen=excluded.last_seen,detached=0",
                   (payload.symbol, payload.base_tf.upper(), now, now))
    return {"ok": True, "symbol": payload.symbol, "base_tf": payload.base_tf}


@app.post("/api/charts/detach")
async def chart_detach(payload: ChartPing, authorization: Annotated[str | None, Header()] = None):
    require_bearer(authorization, "RR13_CHART_TOKEN")
    with connect() as db:
        db.execute("UPDATE rr13_chart_registrations SET detached=1,last_seen=? WHERE symbol=? AND base_tf=?",
                   (int(time.time()), payload.symbol, payload.base_tf.upper()))
    return {"ok": True}


if SITE_DIR.is_dir():
    app.mount("/", StaticFiles(directory=SITE_DIR, html=True), name="site")
