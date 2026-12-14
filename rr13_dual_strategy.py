"""Independent A+ and Main SMC analysis with a conservative agreement layer.

This module is analytical only. It never places orders or modifies live scores.
Each strategy emits its own bias/opportunities; agreement is metadata and is
not treated as evidence of an edge without an explicitly validated OOS record.
"""
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import math
from typing import Any

import pandas as pd
import numpy as np

from rr13_market_intelligence import StructureEvent, TIMEFRAME_MINUTES, analyze_smc


STRATEGY_VERSION = "rr13-dual-0.2.0-weighted-mtf"
ANALYSIS_WEIGHTS = {tf: 1.0 for tf in TIMEFRAME_MINUTES}
ANALYSIS_WEIGHTS.update({"M3": 2.5, "M15": 3.0, "M30": 2.0, "H1": 2.0, "H2": 2.0})
CONFIRMATIONS: dict[str, str] = {
    "liquidity_sweep": "LS",
    "choch": "CHoCH",
    "fvg": "FVG",
    "bos": "BOS",
}


def _iso(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).tz_convert("UTC").isoformat()


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (pd.Timestamp,)):
        return _iso(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _event_id(symbol: str, event: StructureEvent) -> str:
    # Deliberately omits timeframe: the same confirmed market event observed
    # in multiple frames has one identity and cannot inflate confirmation count.
    stamp = pd.Timestamp(event.timestamp).tz_convert("UTC").isoformat()
    level = None if event.level is None else format(float(event.level), ".12g")
    raw = "|".join((symbol.upper(), event.kind, str(event.direction), stamp, str(level)))
    return sha256(raw.encode()).hexdigest()[:24]


def _recent_events(events: list[StructureEvent], frame: pd.DataFrame,
                   lookback_bars: int) -> list[StructureEvent]:
    if frame.empty:
        return []
    times = pd.to_datetime(frame["time"], utc=True, errors="coerce").dropna()
    if times.empty:
        return []
    last = times.max()
    if len(times) > 1:
        span = max(1, int((times.iloc[-1] - times.iloc[-2]).total_seconds()))
    else:
        span = 60
    cutoff = last - pd.Timedelta(seconds=span * max(1, lookback_bars - 1))
    return [e for e in events if cutoff <= pd.Timestamp(e.timestamp) <= last]


def _a_plus(symbol: str, timeframe: str, recent: list[StructureEvent],
            minimum_grade: int) -> dict[str, Any]:
    directions: dict[int, dict[str, StructureEvent]] = {1: {}, -1: {}}
    for event in sorted(recent, key=lambda e: pd.Timestamp(e.timestamp)):
        component = CONFIRMATIONS.get(event.kind)
        if component and event.direction in directions:
            directions[event.direction][component] = event

    opportunities: list[dict[str, Any]] = []
    for direction, found in directions.items():
        if not found:
            continue
        confirmations = [
            {"component": component, "event_id": _event_id(symbol, event),
             "timeframe": timeframe, "confirmed_at": _iso(event.timestamp),
             "level": event.level, "details": event.details}
            for component, event in sorted(found.items(), key=lambda item: pd.Timestamp(item[1].timestamp))
        ]
        # Anchor the opportunity to its latest confirmation. If a lower and a
        # higher timeframe both report that same event, the cards share one ID
        # even when the higher timeframe contributes an additional component.
        anchor = confirmations[-1]["event_id"]
        identity = sha256("|".join((symbol.upper(), str(direction), anchor)).encode()).hexdigest()[:24]
        grade = len(confirmations)
        opportunities.append({
            "opportunity_id": identity,
            "strategy": "A+",
            "direction": "bullish" if direction > 0 else "bearish",
            "direction_value": direction,
            "grade": grade,
            "grade_label": f"A+[{grade}/4]",
            "minimum_grade": minimum_grade,
            "qualified": grade >= minimum_grade,
            "monitoring": grade < minimum_grade,
            "confirmations": confirmations,
            "last_confirmation_utc": max(x["confirmed_at"] for x in confirmations),
        })
    selected = max(opportunities, key=lambda x: (x["grade"], x["last_confirmation_utc"])) if opportunities else None
    bias = selected["direction"] if selected else "neutral"
    return {"active": bool(opportunities), "bias": bias, "opportunities": opportunities,
            "current_grade": selected["grade_label"] if selected else None}


def _main_smc(symbol: str, recent: list[StructureEvent]) -> dict[str, Any]:
    # This bias is derived without consulting A+ output.
    breaks = [e for e in recent if e.kind in {"bos", "choch"} and e.direction in (-1, 1)]
    latest_break = max(breaks, key=lambda e: pd.Timestamp(e.timestamp)) if breaks else None
    if latest_break is None:
        return {"active": False, "bias": "neutral", "opportunities": [],
                "structure": "no confirmed recent BOS/CHoCH"}

    direction = latest_break.direction
    direction_name = "bullish" if direction > 0 else "bearish"
    nearby = [e for e in recent if e.direction == direction]
    triggers = [e for e in nearby if pd.Timestamp(e.timestamp) >= pd.Timestamp(latest_break.timestamp)
                and e.kind in {
        "order_block", "breaker_block", "fvg", "liquidity_sweep", "displacement",
        "equal_highs", "equal_lows", "supply_demand_zone", "trendline_liquidity",
    }]
    trigger = max(triggers, key=lambda e: pd.Timestamp(e.timestamp)) if triggers else latest_break
    key = _event_id(symbol, latest_break) + _event_id(symbol, trigger)
    opportunity_id = sha256((key + str(direction)).encode()).hexdigest()[:24]
    zone = trigger.details if trigger.kind in {"order_block", "breaker_block", "supply_demand_zone"} else {}
    opportunity = {
        "opportunity_id": opportunity_id,
        "strategy": "SMC",
        "direction": direction_name,
        "direction_value": direction,
        "structure": latest_break.kind,
        "structure_at": _iso(latest_break.timestamp),
        "trigger": trigger.kind,
        "trigger_at": _iso(trigger.timestamp),
        "level": trigger.level,
        "zone_high": zone.get("high"),
        "zone_low": zone.get("low"),
        "confirmation_event_id": _event_id(symbol, latest_break),
        "trigger_event_id": _event_id(symbol, trigger),
    }
    return {"active": True, "bias": direction_name, "opportunities": [opportunity],
            "structure": latest_break.kind}


def _weighted_context(frames: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Summarize independent strategy bias across observed frames; never gates execution."""
    result: dict[str, Any] = {}
    for label, key in (("A+", "a_plus"), ("SMC", "smc")):
        total_weight = 0.0
        directional_weight = 0.0
        weighted_direction = 0.0
        contributors = []
        for timeframe, frame in frames.items():
            weight = float(ANALYSIS_WEIGHTS.get(timeframe, 1.0))
            total_weight += weight
            strategy = frame.get(key, {})
            bias = str(strategy.get("bias", "neutral"))
            direction = 1 if bias == "bullish" else -1 if bias == "bearish" else 0
            if key == "a_plus" and direction:
                grades = [int(item.get("grade", 0)) for item in strategy.get("opportunities", [])
                          if item.get("direction") == bias]
                confidence = max(grades, default=0) / 4.0
            else:
                confidence = 1.0 if direction else 0.0
            contribution = weight * direction * confidence
            weighted_direction += contribution
            if direction:
                directional_weight += weight
                contributors.append({
                    "timeframe": timeframe, "weight": weight, "bias": bias,
                    "confidence": round(confidence, 3),
                    "weighted_contribution": round(contribution, 3),
                })
        score = weighted_direction / total_weight if total_weight else 0.0
        if score >= 0.2:
            bias = "bullish"
        elif score <= -0.2:
            bias = "bearish"
        elif directional_weight:
            bias = "mixed"
        else:
            bias = "neutral"
        result[label] = {
            "bias": bias, "score": round(score, 4),
            "directional_weight": round(directional_weight, 2),
            "available_weight": round(total_weight, 2),
            "coverage": round(directional_weight / total_weight, 4) if total_weight else 0.0,
            "contributors": contributors,
            "analysis_only": True,
        }
    return result


def classify_agreement(a_plus: dict[str, Any], smc: dict[str, Any],
                       validation: dict[str, Any] | None = None,
                       minimum_oos_samples: int = 100) -> dict[str, Any]:
    """Classify agreement; only independently validated OOS evidence may lift quality."""
    a_active, s_active = bool(a_plus.get("active")), bool(smc.get("active"))
    a_dir, s_dir = a_plus.get("bias", "neutral"), smc.get("bias", "neutral")
    if a_active and s_active:
        classification = ("bullish_agreement" if a_dir == s_dir == "bullish" else
                          "bearish_agreement" if a_dir == s_dir == "bearish" else "conflict")
    elif a_active:
        classification = "independent_a_plus"
    elif s_active:
        classification = "independent_smc"
    else:
        classification = "no_signal"

    validation = validation or {}
    samples = int(validation.get("oos_samples", 0) or 0)
    delta = float(validation.get("combined_minus_best_individual_expectancy_r", 0) or 0)
    lower = float(validation.get("expectancy_delta_lower_95ci_r", 0) or 0)
    validated = bool(validation.get("frozen_oos", False) and samples >= minimum_oos_samples
                     and delta > 0 and lower > 0)
    return _json_safe({
        "classification": classification,
        "direction": a_dir if classification == "bullish_agreement" else
                     s_dir if classification == "bearish_agreement" else
                     a_dir if classification == "independent_a_plus" else
                     s_dir if classification == "independent_smc" else "conflict" if classification == "conflict" else "neutral",
        "quality_uplift_supported": validated and classification in {"bullish_agreement", "bearish_agreement"},
        "historical_validation": {"valid": validated, "oos_samples": samples,
                                  "expectancy_delta_r": delta,
                                  "expectancy_delta_lower_95ci_r": lower,
                                  "frozen_oos": bool(validation.get("frozen_oos", False))},
        # A conflict blocks only a combined entry. Either independent strategy
        # remains observable and can still be evaluated by the common risk layer.
        "combined_entry_restriction": "conflict_requires_configured_review" if classification == "conflict" else None,
        "independent_entries_preserved": classification in {"independent_a_plus", "independent_smc"},
    })


def analyze_dual_strategy(symbol: str, bars_by_timeframe: Mapping[str, pd.DataFrame],
                           minimum_grade: int = 3, lookback_bars: int = 30,
                           validation: dict[str, Any] | None = None) -> dict[str, Any]:
    """Analyze supplied closed bars independently by timeframe and summarize.

    Callers should pass completed candles only. No resampling or synthetic bars
    are performed here, avoiding hidden timezone/session assumptions.
    """
    if not 1 <= int(minimum_grade) <= 4:
        raise ValueError("minimum_grade must be between 1 and 4")
    if lookback_bars < 1:
        raise ValueError("lookback_bars must be positive")
    frames: dict[str, Any] = {}
    opportunities: dict[tuple[str, str], dict[str, Any]] = {}
    seen_event_ids: set[str] = set()
    duplicate_event_count = 0
    for timeframe, frame in bars_by_timeframe.items():
        tf = timeframe.upper()
        if tf not in TIMEFRAME_MINUTES:
            raise ValueError(f"Unsupported MT5 timeframe: {timeframe}")
        if frame is None or frame.empty:
            continue
        events = analyze_smc(frame)
        recent = _recent_events(events, frame, lookback_bars)
        a_plus = _a_plus(symbol, tf, recent, int(minimum_grade))
        smc = _main_smc(symbol, recent)
        agreement = classify_agreement(a_plus, smc, validation)
        event_ids = []
        for event in recent:
            event_id = _event_id(symbol, event)
            if event_id in seen_event_ids:
                duplicate_event_count += 1
            else:
                seen_event_ids.add(event_id)
                event_ids.append(event_id)
        timestamps = pd.to_datetime(frame["time"], utc=True, errors="coerce").dropna()
        frames[tf] = {
            "analysis_weight": ANALYSIS_WEIGHTS.get(tf, 1.0),
            "analysis_priority": "focus" if ANALYSIS_WEIGHTS.get(tf, 1.0) > 1.0 else "standard",
            "as_of_utc": _iso(timestamps.max()) if len(timestamps) else None,
            "bar_count": len(frame),
            "a_plus": a_plus,
            "smc": smc,
            "agreement": agreement,
            "event_ids": event_ids,
        }
        for strategy, items in (("A+", a_plus["opportunities"]),
                                ("SMC", smc["opportunities"])):
            for item in items:
                key = (strategy, item["opportunity_id"])
                existing = opportunities.get(key)
                if existing is None:
                    opportunities[key] = {**item, "observed_timeframes": [tf],
                                          "strategy": strategy}
                elif tf not in existing["observed_timeframes"]:
                    existing["observed_timeframes"].append(tf)
                    if int(item.get("grade", 0)) > int(existing.get("grade", 0)):
                        existing["grade"] = item["grade"]
                        existing["grade_label"] = item.get("grade_label")
                        existing["qualified"] = item.get("qualified")
    return _json_safe({
        "schema_version": 1,
        "strategy_version": STRATEGY_VERSION,
        "symbol": symbol,
        "minimum_grade": int(minimum_grade),
        "lookback_bars": int(lookback_bars),
        "timeframes": frames,
        "timeframe_weights": ANALYSIS_WEIGHTS,
        "weighted_context": _weighted_context(frames),
        "unique_opportunities": list(opportunities.values()),
        "cross_timeframe_duplicate_events": duplicate_event_count,
        "execution_enabled": False,
        "validation_status": "research_only_until_frozen_oos_validation",
    })
