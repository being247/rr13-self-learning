"""Source-aware multi-timeframe market structures and setup qualification.

This module does not place orders or combine provider prices. It builds derived
bars only from observed source bars and emits explainable SMC event records.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Iterable

import numpy as np
import pandas as pd


# MT5-supported periods requested by the project brief. Dukascopy-native
# periods are a separate provider capability and are not assumed to match this.
TIMEFRAME_MINUTES: dict[str, int | None] = {
    "M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5, "M6": 6,
    "M10": 10, "M12": 12, "M15": 15, "M20": 20, "M30": 30,
    "H1": 60, "H2": 120, "H3": 180, "H4": 240, "H6": 360,
    "H8": 480, "H12": 720, "D1": 1440, "W1": 10080, "MN1": None,
}


@dataclass(frozen=True)
class StructureEvent:
    timestamp: pd.Timestamp
    kind: str
    direction: int
    level: float | None
    details: dict[str, object]


def timeframe_minutes(timeframe: str) -> int | None:
    try:
        return TIMEFRAME_MINUTES[timeframe.upper()]
    except KeyError as exc:
        raise ValueError(f"Unsupported MT5 timeframe: {timeframe}") from exc


def _utc_index(frame: pd.DataFrame) -> pd.DataFrame:
    required = {"time", "open", "high", "low", "close"}
    if not required.issubset(frame.columns):
        raise ValueError(f"bars must include {sorted(required)}")
    result = frame.copy()
    result["time"] = pd.to_datetime(result["time"], utc=True, errors="coerce")
    result = result.dropna(subset=["time"]).sort_values("time")
    result = result.drop_duplicates("time", keep="last").set_index("time")
    for column in ("open", "high", "low", "close"):
        result[column] = pd.to_numeric(result[column], errors="coerce")
    return result.dropna(subset=["open", "high", "low", "close"])


def aggregate_observed_bars(frame: pd.DataFrame, source_tf: str, target_tf: str) -> pd.DataFrame:
    """Aggregate real lower-period bars; empty intervals are never synthesized.

    A returned candle's ``source_count`` records how many observed source bars
    contributed. Session gaps remain gaps in the result. For W1/MN1, bins use
    UTC calendar boundaries; broker-specific session alignment is kept in
    source metadata and should be applied before aggregation when required.
    """
    source_minutes = timeframe_minutes(source_tf)
    target_minutes = timeframe_minutes(target_tf)
    if source_minutes is None:
        raise ValueError("MN1 cannot be used as a lower-timeframe source")
    if target_tf.upper() == "MN1":
        if source_minutes > 1440:
            raise ValueError("Monthly bars require daily or lower source data")
        rule = "MS"
        expected = None
    else:
        if target_minutes is None or target_minutes < source_minutes or target_minutes % source_minutes:
            raise ValueError(f"{target_tf} is not an integer multiple of {source_tf}")
        expected = target_minutes // source_minutes
        if target_tf.upper() == "W1":
            rule = "W-MON"
        else:
            rule = f"{target_minutes}min"

    src = _utc_index(frame)
    if src.empty:
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "source_count"])
    aggregations: dict[str, str] = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in src:
        aggregations["volume"] = "sum"
    if "bid_volume" in src:
        aggregations["bid_volume"] = "sum"
    if "ask_volume" in src:
        aggregations["ask_volume"] = "sum"
    if "spread" in src:
        aggregations["spread"] = "mean"
    bars = src.resample(rule, label="left", closed="left", origin="epoch").agg(aggregations)
    bars["source_count"] = src["close"].resample(rule, label="left", closed="left", origin="epoch").count()
    bars = bars.loc[bars["source_count"] > 0].reset_index(names="time")
    bars["source_timeframe"] = source_tf.upper()
    bars["target_timeframe"] = target_tf.upper()
    if expected is not None:
        bars["expected_source_count"] = expected
        bars["source_coverage"] = np.minimum(1.0, bars["source_count"] / expected)
    else:
        bars["expected_source_count"] = None
        bars["source_coverage"] = None
    return bars


def validate_bars(frame: pd.DataFrame, timeframe: str) -> dict[str, object]:
    """Return auditable quality counts without deleting or filling records."""
    if not set(("time", "open", "high", "low", "close")).issubset(frame.columns):
        raise ValueError("bars are missing required OHLC fields")
    raw = frame.copy()
    raw["time"] = pd.to_datetime(raw["time"], utc=True, errors="coerce")
    vals = raw[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
    finite = np.isfinite(vals.to_numpy(dtype=float)).all(axis=1)
    envelope = (vals.high >= vals[["open", "close", "low"]].max(axis=1)) & (vals.low <= vals[["open", "close", "high"]].min(axis=1))
    timestamps = raw["time"].dropna().sort_values()
    duplicated = int(raw["time"].duplicated().sum())
    mins = timeframe_minutes(timeframe)
    expected_seconds = mins * 60 if mins else None
    gap_count = 0
    if expected_seconds and len(timestamps) > 1:
        gap_count = int(((timestamps.diff().dt.total_seconds().dropna() > expected_seconds * 1.5)).sum())
    row_count = len(raw)
    valid = finite & envelope.to_numpy() & raw["time"].notna().to_numpy()
    return {
        "rows": row_count,
        "valid_rows": int(valid.sum()),
        "invalid_ohlc": int((~(finite & envelope.to_numpy())).sum()),
        "invalid_timestamps": int(raw["time"].isna().sum()),
        "duplicates": duplicated,
        "observed_gaps": gap_count,
        "quality_score": round(float(valid.mean()) if row_count else 0.0, 6),
        "first_utc": timestamps.iloc[0].isoformat() if len(timestamps) else None,
        "last_utc": timestamps.iloc[-1].isoformat() if len(timestamps) else None,
    }


def _confirmed_pivots(values: np.ndarray, left: int, right: int, high: bool) -> list[tuple[int, float, int]]:
    pivots = []
    for i in range(left, len(values) - right):
        window = values[i-left:i+right+1]
        v = values[i]
        if (v == window.max() if high else v == window.min()):
            # Equal extrema in the left-hand window disqualify the candidate;
            # equal right extrema resolve deterministically to the earlier bar.
            if high and np.any(values[i-left:i] >= v):
                continue
            if not high and np.any(values[i-left:i] <= v):
                continue
            pivots.append((i, float(v), i + right))
    return pivots


def analyze_smc(frame: pd.DataFrame, swing_left: int = 3, swing_right: int = 3,
                equal_tolerance_atr: float = 0.08, displacement_atr: float = 1.2,
                range_lookback: int = 20, ob_max_age_bars: int = 30) -> list[StructureEvent]:
    """Find confirmed, explainable SMC structures without future leakage.

    Pivot events are timestamped when their right-side confirmation is known,
    never at the earlier pivot candle. Every event includes the originating
    pivot/confirmation indices and levels so downstream scores can be audited.
    """
    df = _utc_index(frame)
    if len(df) < max(20, swing_left + swing_right + 5):
        return []
    high, low = df.high.to_numpy(float), df.low.to_numpy(float)
    opn, close = df.open.to_numpy(float), df.close.to_numpy(float)
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
    atr = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    piv_hi = _confirmed_pivots(high, swing_left, swing_right, True)
    piv_lo = _confirmed_pivots(low, swing_left, swing_right, False)
    events: list[StructureEvent] = []
    index = df.index

    hi_by_confirm: dict[int, list[tuple[int, float, int]]] = {}
    lo_by_confirm: dict[int, list[tuple[int, float, int]]] = {}
    for pivot in piv_hi:
        hi_by_confirm.setdefault(pivot[2], []).append(pivot)
    for pivot in piv_lo:
        lo_by_confirm.setdefault(pivot[2], []).append(pivot)
    confirmed_hi: list[tuple[int, float, int]] = []
    confirmed_lo: list[tuple[int, float, int]] = []
    order_block_zones: list[dict[str, object]] = []
    fvg_zones: list[dict[str, object]] = []
    emitted_high_trendlines: set[tuple[int, int]] = set()
    emitted_low_trendlines: set[tuple[int, int]] = set()
    trend = 0
    previous_session = None
    previous_location = None
    daily = df.groupby(df.index.floor("D")).agg(high=("high", "max"), low=("low", "min"))
    daily["prev_high"], daily["prev_low"] = daily.high.shift(1), daily.low.shift(1)
    # Period bins use the UTC wall-clock calendar; dropping tz only for this
    # calendar key avoids pandas' warning while the actual timestamps stay UTC.
    weekly = df.groupby(df.index.tz_localize(None).to_period("W-SUN")).agg(high=("high", "max"), low=("low", "min"))
    weekly["prev_high"], weekly["prev_low"] = weekly.high.shift(1), weekly.low.shift(1)
    previous_day = None
    for i in range(1, len(df)):
        new_hi = hi_by_confirm.get(i, [])
        new_lo = lo_by_confirm.get(i, [])
        for p in new_hi:
            events.append(StructureEvent(index[i], "swing_high", 1, p[1],
                                         {"pivot_index": p[0], "confirmed_index": i}))
            if confirmed_hi:
                previous = confirmed_hi[-1]
                tolerance = max(atr[i] * equal_tolerance_atr, 1e-12)
                relation = ("higher_high" if p[1] > previous[1] + tolerance else
                            "lower_high" if p[1] < previous[1] - tolerance else "equal_highs")
                relation_direction = 1 if relation == "higher_high" else -1 if relation == "lower_high" else 0
                events.append(StructureEvent(index[i], relation, relation_direction, p[1],
                                             {"pivot_index": p[0], "previous_pivot_index": previous[0],
                                              "previous_level": previous[1]}))
            if confirmed_hi and abs(p[1] - confirmed_hi[-1][1]) <= max(atr[i] * equal_tolerance_atr, 1e-12):
                events.append(StructureEvent(index[i], "equal_highs", 1, p[1],
                                             {"other_level": confirmed_hi[-1][1], "tolerance": atr[i] * equal_tolerance_atr}))
            external = p[1] >= float(np.max(high[max(0, i-range_lookback):i+1]))
            events.append(StructureEvent(index[i], "external_liquidity" if external else "internal_liquidity",
                                         1, p[1], {"side": "buy_side", "pivot_index": p[0]}))
        for p in new_lo:
            events.append(StructureEvent(index[i], "swing_low", -1, p[1],
                                         {"pivot_index": p[0], "confirmed_index": i}))
            if confirmed_lo:
                previous = confirmed_lo[-1]
                tolerance = max(atr[i] * equal_tolerance_atr, 1e-12)
                relation = ("higher_low" if p[1] > previous[1] + tolerance else
                            "lower_low" if p[1] < previous[1] - tolerance else "equal_lows")
                relation_direction = 1 if relation == "higher_low" else -1 if relation == "lower_low" else 0
                events.append(StructureEvent(index[i], relation, relation_direction, p[1],
                                             {"pivot_index": p[0], "previous_pivot_index": previous[0],
                                              "previous_level": previous[1]}))
            if confirmed_lo and abs(p[1] - confirmed_lo[-1][1]) <= max(atr[i] * equal_tolerance_atr, 1e-12):
                events.append(StructureEvent(index[i], "equal_lows", -1, p[1],
                                             {"other_level": confirmed_lo[-1][1], "tolerance": atr[i] * equal_tolerance_atr}))
            external = p[1] <= float(np.min(low[max(0, i-range_lookback):i+1]))
            events.append(StructureEvent(index[i], "external_liquidity" if external else "internal_liquidity",
                                         -1, p[1], {"side": "sell_side", "pivot_index": p[0]}))

        if confirmed_hi and close[i] > confirmed_hi[-1][1] and close[i-1] <= confirmed_hi[-1][1]:
            kind = "bos" if trend >= 0 else "choch"
            trend = 1
            events.append(StructureEvent(index[i], kind, 1, confirmed_hi[-1][1],
                                         {"pivot_index": confirmed_hi[-1][0], "confirmation_index": i, "trend_after": trend}))
            if kind == "choch":
                events.append(StructureEvent(index[i], "market_structure_shift", 1, confirmed_hi[-1][1],
                                             {"pivot_index": confirmed_hi[-1][0], "confirmation_index": i}))
            origins = [k for k in range(max(0, i - 8), i) if close[k] < opn[k]]
            if origins:
                ob = origins[-1]
                zone = {"direction": 1, "high": float(high[ob]), "low": float(low[ob]),
                        "origin_index": ob, "born_index": i, "state": "active"}
                order_block_zones.append(zone)
                events.append(StructureEvent(index[i], "order_block", 1, float(high[ob]),
                                             {"high": float(high[ob]), "low": float(low[ob]),
                                              "origin_index": ob, "quality": "unmitigated"}))
                events.append(StructureEvent(index[i], "supply_demand_zone", 1, float(high[ob]),
                                             {"zone_type": "demand", "high": float(high[ob]),
                                              "low": float(low[ob]), "origin_index": ob,
                                              "confirmation_index": i}))
        if confirmed_lo and close[i] < confirmed_lo[-1][1] and close[i-1] >= confirmed_lo[-1][1]:
            kind = "bos" if trend <= 0 else "choch"
            trend = -1
            events.append(StructureEvent(index[i], kind, -1, confirmed_lo[-1][1],
                                         {"pivot_index": confirmed_lo[-1][0], "confirmation_index": i, "trend_after": trend}))
            if kind == "choch":
                events.append(StructureEvent(index[i], "market_structure_shift", -1, confirmed_lo[-1][1],
                                             {"pivot_index": confirmed_lo[-1][0], "confirmation_index": i}))
            origins = [k for k in range(max(0, i - 8), i) if close[k] > opn[k]]
            if origins:
                ob = origins[-1]
                zone = {"direction": -1, "high": float(high[ob]), "low": float(low[ob]),
                        "origin_index": ob, "born_index": i, "state": "active"}
                order_block_zones.append(zone)
                events.append(StructureEvent(index[i], "order_block", -1, float(low[ob]),
                                             {"high": float(high[ob]), "low": float(low[ob]),
                                              "origin_index": ob, "quality": "unmitigated"}))
                events.append(StructureEvent(index[i], "supply_demand_zone", -1, float(low[ob]),
                                             {"zone_type": "supply", "high": float(high[ob]),
                                              "low": float(low[ob]), "origin_index": ob,
                                              "confirmation_index": i}))

        for zone in order_block_zones:
            if zone["state"] == "active" and i > int(zone["born_index"]):
                if i - int(zone["born_index"]) > ob_max_age_bars:
                    zone["state"] = "expired"
                    continue
                touched = low[i] <= float(zone["high"]) and high[i] >= float(zone["low"])
                broken = (close[i] < float(zone["low"]) if zone["direction"] == 1
                          else close[i] > float(zone["high"]))
                if broken:
                    zone["state"] = "breaker"
                    events.append(StructureEvent(index[i], "breaker_block", -int(zone["direction"]),
                                                 float(zone["high"] if zone["direction"] == 1 else zone["low"]),
                                                 {"high": zone["high"], "low": zone["low"],
                                                  "origin_index": zone["origin_index"]}))
                elif touched:
                    zone["state"] = "mitigated"
                    events.append(StructureEvent(index[i], "mitigation_block", int(zone["direction"]),
                                                 float(zone["high"] if zone["direction"] == 1 else zone["low"]),
                                                 {"high": zone["high"], "low": zone["low"],
                                                  "origin_index": zone["origin_index"]}))
        order_block_zones = [zone for zone in order_block_zones if zone["state"] == "active"]

        recent_hi = confirmed_hi[-1] if confirmed_hi and i-confirmed_hi[-1][2] <= 20 else None
        recent_lo = confirmed_lo[-1] if confirmed_lo and i-confirmed_lo[-1][2] <= 20 else None
        if recent_hi and high[i] > recent_hi[1] and close[i] < recent_hi[1]:
            events.append(StructureEvent(index[i], "liquidity_sweep", -1, recent_hi[1],
                                         {"pool": "buy_side", "wick": high[i] - recent_hi[1]}))
        if recent_lo and low[i] < recent_lo[1] and close[i] > recent_lo[1]:
            events.append(StructureEvent(index[i], "liquidity_sweep", 1, recent_lo[1],
                                         {"pool": "sell_side", "wick": recent_lo[1] - low[i]}))
        # A sweep of the most recent internal swing, before taking external
        # liquidity, is recorded as a possible inducement candidate.
        if recent_hi and high[i] > recent_hi[1] and close[i] < recent_hi[1]:
            events.append(StructureEvent(index[i], "inducement", -1, recent_hi[1],
                                         {"swept_pivot_index": recent_hi[0]}))
        if recent_lo and low[i] < recent_lo[1] and close[i] > recent_lo[1]:
            events.append(StructureEvent(index[i], "inducement", 1, recent_lo[1],
                                         {"swept_pivot_index": recent_lo[0]}))

        if i >= 2:
            if low[i] > high[i-2]:
                fvg_zones.append({"direction": 1, "lower": float(high[i-2]),
                                  "upper": float(low[i]), "born_index": i})
                events.append(StructureEvent(index[i], "fvg", 1, (low[i] + high[i-2]) / 2,
                                             {"lower": high[i-2], "upper": low[i], "state": "unfilled"}))
            if high[i] < low[i-2]:
                fvg_zones.append({"direction": -1, "lower": float(high[i]),
                                  "upper": float(low[i-2]), "born_index": i})
                events.append(StructureEvent(index[i], "fvg", -1, (high[i] + low[i-2]) / 2,
                                             {"lower": high[i], "upper": low[i-2], "state": "unfilled"}))
        for zone in fvg_zones:
            if i <= int(zone["born_index"]):
                continue
            midpoint = (float(zone["lower"]) + float(zone["upper"])) / 2
            filled = low[i] <= midpoint if zone["direction"] == 1 else high[i] >= midpoint
            if filled:
                events.append(StructureEvent(index[i], "fvg_mitigation", int(zone["direction"]), midpoint,
                                             {"lower": zone["lower"], "upper": zone["upper"],
                                              "origin_index": zone["born_index"]}))
                zone["filled"] = True
        fvg_zones = [z for z in fvg_zones if not z.get("filled") and i-int(z["born_index"]) <= ob_max_age_bars]
        body = abs(close[i] - opn[i])
        if atr[i] > 0 and body >= displacement_atr * atr[i]:
            events.append(StructureEvent(index[i], "displacement", 1 if close[i] > opn[i] else -1,
                                         close[i], {"body_atr": body / atr[i]}))

        if i >= range_lookback:
            top = float(np.max(high[i-range_lookback:i]))
            bottom = float(np.min(low[i-range_lookback:i]))
            midpoint = (top + bottom) / 2
            location = "premium" if close[i] > midpoint else "discount"
            if location != previous_location:
                events.append(StructureEvent(index[i], "dealing_range", 0, midpoint,
                                             {"high": top, "low": bottom, "location": location}))
                previous_location = location
        hour = index[i].hour
        session = "asia" if hour < 7 else "london" if hour < 12 else "new_york" if hour < 21 else "rollover"
        if session != previous_session:
            events.append(StructureEvent(index[i], "session", 0, None, {"session": session}))
            previous_session = session
        day = index[i].floor("D")
        if day != previous_day:
            row = daily.loc[day]
            if pd.notna(row.prev_high) and pd.notna(row.prev_low):
                events.append(StructureEvent(index[i], "previous_day_levels", 0, None,
                                             {"high": float(row.prev_high), "low": float(row.prev_low)}))
            previous_day = day
            week_row = weekly.loc[index[i].tz_localize(None).to_period("W-SUN")]
            if pd.notna(week_row.prev_high) and pd.notna(week_row.prev_low):
                events.append(StructureEvent(index[i], "previous_week_levels", 0, None,
                                             {"high": float(week_row.prev_high), "low": float(week_row.prev_low)}))

        confirmed_hi.extend(new_hi)
        confirmed_lo.extend(new_lo)

        # A line is formed only from two already-confirmed pivots. A sweep is
        # emitted once per line when a later wick crosses it and closes back.
        if len(confirmed_hi) >= 2:
            p0, p1 = confirmed_hi[-2:]
            line_key = (p0[0], p1[0])
            if p1[0] > p0[0] and i > p1[0] and line_key not in emitted_high_trendlines:
                projected = p1[1] + (p1[1] - p0[1]) / (p1[0] - p0[0]) * (i - p1[0])
                if high[i] > projected and close[i] < projected:
                    events.append(StructureEvent(index[i], "trendline_liquidity", -1, float(projected),
                                                 {"side": "buy_side", "pivot_indices": list(line_key),
                                                  "sweep_wick": float(high[i] - projected)}))
                    emitted_high_trendlines.add(line_key)
        if len(confirmed_lo) >= 2:
            p0, p1 = confirmed_lo[-2:]
            line_key = (p0[0], p1[0])
            if p1[0] > p0[0] and i > p1[0] and line_key not in emitted_low_trendlines:
                projected = p1[1] + (p1[1] - p0[1]) / (p1[0] - p0[0]) * (i - p1[0])
                if low[i] < projected and close[i] > projected:
                    events.append(StructureEvent(index[i], "trendline_liquidity", 1, float(projected),
                                                 {"side": "sell_side", "pivot_indices": list(line_key),
                                                  "sweep_wick": float(projected - low[i])}))
                    emitted_low_trendlines.add(line_key)

    return events


def classify_market_regime(frame: pd.DataFrame, window: int = 100) -> dict[str, object]:
    """Describe trend/volatility state without using future observations."""
    df = _utc_index(frame)
    if len(df) < max(20, window // 2):
        return {"regime": "unstable", "trend": "unknown", "volatility": "unknown",
                "sample_count": len(df), "reason": "insufficient observations"}
    close = df.close.to_numpy(float)
    high, low = df.high.to_numpy(float), df.low.to_numpy(float)
    ret = pd.Series(close).pct_change().dropna()
    recent_vol = float(ret.tail(window).std(ddof=0))
    rolling_vol = ret.rolling(window, min_periods=max(10, window // 2)).std(ddof=0).dropna()
    if rolling_vol.empty or not np.isfinite(recent_vol):
        return {"regime": "unstable", "trend": "unknown", "volatility": "unknown",
                "sample_count": len(df), "reason": "volatility estimate unavailable"}
    q_low, q_high = rolling_vol.quantile([0.25, 0.75]).to_numpy(float)
    volatility = "high" if recent_vol >= q_high else "low" if recent_vol <= q_low else "normal"
    span = min(window, len(df) - 1)
    net_move = abs(close[-1] - close[-span-1])
    path = float(np.abs(np.diff(close[-span-1:])).sum())
    efficiency = net_move / path if path > 0 else 0.0
    trend = "trending" if efficiency >= 0.45 else "ranging" if efficiency <= 0.2 else "transition"
    recent_range = float(np.max(high[-span:]) - np.min(low[-span:]))
    unstable = not np.isfinite(recent_range) or recent_range <= 0 or volatility == "high" and trend == "transition"
    return {"regime": "unstable" if unstable else trend, "trend": trend,
            "volatility": volatility, "efficiency": round(efficiency, 6),
            "recent_volatility": recent_vol, "sample_count": len(df),
            "window": window, "reason": "high volatility transition" if unstable else "structure and realized volatility"}


def score_setup(events: Iterable[StructureEvent], direction: int,
                higher_timeframe_aligned: bool = False, historical_edge: bool = False,
                regime_stable: bool = True, rr: float = 3.0) -> dict[str, object]:
    """Create an explainable setup score; callers must separately validate OOS."""
    same = [e for e in events if e.direction in (direction, 0)]
    kinds = {e.kind for e in same}
    points: dict[str, int] = {
        "structure": 2 if "bos" in kinds or "choch" in kinds else 0,
        "liquidity": 2 if "liquidity_sweep" in kinds else (1 if "equal_highs" in kinds or "equal_lows" in kinds else 0),
        "displacement": 2 if "displacement" in kinds else 0,
        "fvg": 1 if "fvg" in kinds else 0,
        "order_block": 1 if "order_block" in kinds else 0,
        "multi_timeframe": 1 if higher_timeframe_aligned else 0,
        "historical_pattern": 1 if historical_edge else 0,
        "regime": 1 if regime_stable else 0,
        "risk_reward": 1 if rr >= 3.0 else 0,
    }
    return {"score": sum(points.values()), "components": points,
            "reasons": [name for name, value in points.items() if value > 0],
            "direction": "long" if direction > 0 else "short"}


def adaptive_a_plus_threshold(out_of_sample: pd.DataFrame, base_threshold: int = 7,
                              minimum_samples: int = 30) -> dict[str, object]:
    """Raise, never lower, the configured threshold using a qualified OOS set."""
    required = {"score", "r_multiple"}
    if not required.issubset(out_of_sample.columns):
        raise ValueError("out_of_sample must contain score and r_multiple")
    accepted = out_of_sample.replace([np.inf, -np.inf], np.nan).dropna(subset=["score", "r_multiple"])
    if len(accepted) < minimum_samples:
        return {"threshold": base_threshold, "sample_count": len(accepted), "updated": False,
                "reason": "minimum out-of-sample sample not met"}
    winners = accepted.loc[accepted.r_multiple > 0, "score"]
    if len(winners) < minimum_samples:
        return {"threshold": base_threshold, "sample_count": len(accepted), "updated": False,
                "reason": "not enough positive out-of-sample setups"}
    # Higher threshold selects the upper-quartile successful quality band.
    candidate = int(np.ceil(winners.quantile(0.75)))
    threshold = max(int(base_threshold), candidate)
    return {"threshold": threshold, "sample_count": len(accepted),
            "updated": threshold > base_threshold,
            "reason": "OOS-calibrated upward only" if threshold > base_threshold else "base threshold retained"}


def event_records(events: Iterable[StructureEvent]) -> list[dict[str, object]]:
    return [{**asdict(event), "timestamp": event.timestamp.isoformat()} for event in events]
