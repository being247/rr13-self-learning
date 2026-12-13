"""Instrument aliases and strict broker-symbol resolution helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config" / "instruments.json").read_text(encoding="utf-8"))


def normalize_symbol(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def canonical_for_broker_symbol(broker_symbol: str) -> str:
    """Return one unambiguous configured canonical symbol, or the broker name.

    Prefix/suffix matches support broker suffixes such as ``EURUSDm``. If two
    configured instruments could match, do not guess or merge their history.
    """
    target = normalize_symbol(broker_symbol)
    matches = set()
    for canonical, row in CONFIG["instruments"].items():
        aliases = [canonical, *row.get("broker_candidates", [])]
        for alias in aliases:
            key = normalize_symbol(alias)
            if key and (target == key or target.startswith(key) or key.startswith(target)):
                matches.add(canonical)
    if len(matches) == 1:
        return matches.pop()
    return broker_symbol


def resolve_broker_symbol(canonical: str, broker_symbols: list[str]) -> str | None:
    """Resolve a broker suffix/prefix only when the result is unique."""
    spec = CONFIG["instruments"].get(canonical)
    if not spec:
        raise ValueError(f"Unknown canonical instrument: {canonical}")
    aliases = {normalize_symbol(canonical), *(normalize_symbol(x) for x in spec.get("broker_candidates", []))}
    exact = [name for name in broker_symbols if normalize_symbol(name) in aliases]
    candidates = exact or [name for name in broker_symbols
                           if any(normalize_symbol(name).startswith(alias) or alias.startswith(normalize_symbol(name))
                                  for alias in aliases if alias)]
    candidates = sorted(set(candidates))
    if len(candidates) > 1:
        raise ValueError(f"Ambiguous broker symbols for {canonical}: {', '.join(candidates)}")
    return candidates[0] if candidates else None
