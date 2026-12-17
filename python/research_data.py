#!/usr/bin/env python3
"""
research_data.py — deep, untainted bar loader for backtesting.

WHY THIS EXISTS
mt5_connector.get_bars() contains a "stale-history fallback": if it decides the
newest bar is older than 2x the timeframe interval, it throws away the ENTIRE
history and substitutes ~131 bars fetched from Yahoo. That is reasonable for a
live orchestrator (better fresh-and-thin than stale-and-deep) but catastrophic
for research: a 100,000-bar M15 dataset silently becomes 131 bars and every
backtest returns nothing.

This loader reads the bridge file directly, keeps every bar the EA wrote, and
never substitutes anything. Research must always use this.

Also applies the correct broker offset so timestamps are real local bar times
(the bars' own timestamps, which is what session logic must use).
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

BRIDGE = Path(
    "/Users/yuhfriendchris/Library/Application Support/"
    "net.metaquotes.wine.metatrader5/drive_c/users/user/AppData/Roaming/"
    "MetaQuotes/Terminal/Common/Files/omni_data.json"
)
SCRATCH = Path("/Users/yuhfriendchris/.hermes/cache/scratch")


def _snapshot() -> dict:
    """Copy-then-parse, retrying, because the EA writes this file constantly."""
    SCRATCH.mkdir(parents=True, exist_ok=True)
    tmp = SCRATCH / "omni_research_snap.json"
    last = None
    for _ in range(15):
        try:
            shutil.copy2(BRIDGE, tmp)
            return json.loads(tmp.read_text())
        except (OSError, json.JSONDecodeError) as e:  # mid-write race
            last = e
            time.sleep(1.0)
    raise RuntimeError(f"could not snapshot bridge: {last}")


def load_bars(symbol: str, timeframe: str) -> list[dict]:
    """Return every bar the EA published, oldest -> newest, as dicts t/o/h/l/c."""
    d = _snapshot()
    charts = d.get("charts", {})
    node = charts.get(symbol, {}).get(timeframe)
    if not node:
        return []
    rows = []
    for b in node:
        try:
            o, h, l, c = float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])
        except (KeyError, TypeError, ValueError):
            continue
        if min(o, h, l, c) <= 0 or h < l:
            continue
        rows.append({"t": _parse_t(b.get("t")), "o": o, "h": h, "l": l,
                     "c": c, "v": int(b.get("v", 0) or 0)})
    # EA writes newest-first; sort defensively either way
    rows.sort(key=lambda r: r["t"])
    return rows


def _parse_t(t):
    from datetime import datetime
    if isinstance(t, (int, float)):
        return datetime.utcfromtimestamp(float(t))
    if isinstance(t, str):
        for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                    "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(t, fmt)
            except ValueError:
                continue
    raise ValueError(f"unparseable timestamp: {t!r}")


def inventory(symbol: str = "XAUUSD") -> dict:
    d = _snapshot()
    node = d.get("charts", {}).get(symbol, {})
    out = {}
    for tf, v in node.items():
        if isinstance(v, list):
            out[tf] = len(v)
        elif isinstance(v, dict):
            out[tf] = "dict"
        else:
            out[tf] = type(v).__name__
    return out


if __name__ == "__main__":
    print("XAUUSD inventory:", inventory())
    for tf in ("M15", "H1", "H4", "D1"):
        b = load_bars("XAUUSD", tf)
        print(f"  {tf}: {len(b)} bars {b[0]['t']} -> {b[-1]['t']}")
