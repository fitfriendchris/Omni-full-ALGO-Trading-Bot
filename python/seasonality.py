#!/usr/bin/env python3
"""seasonality.py — where does gold actually have measurable structure?

Tests the two anomalies that survive in most liquid markets:
  1. Time-series momentum on D1 (the most robust documented edge in futures).
  2. Intraday hour-of-day drift (session bias), measured per broker hour with
     per-year stability so a lucky window can be told from a persistent one.
"""
from __future__ import annotations

import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

SPREAD = 0.53


def load(sym="XAUUSD"):
    d1 = P.norm(P.mt5_connector.get_bars(sym, "D1", 2000))
    h1 = P.norm(P.mt5_connector.get_bars(sym, "H1", 20000))
    return d1, h1


def tstat(xs):
    n = len(xs)
    if n < 3:
        return 0.0
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return m / (sd / math.sqrt(n)) if sd else 0.0


# ─────────── 1. D1 time-series momentum ───────────
def momentum(d1, lookback, hold=1):
    rs = []
    yrs = defaultdict(list)
    for i in range(lookback, len(d1) - hold):
        past = d1[i]["c"] - d1[i - lookback]["c"]
        if past == 0:
            continue
        pos = 1 if past > 0 else -1
        pnl = (d1[i + hold]["c"] - d1[i]["c"]) * pos
        rs.append(pnl)
        yrs[str(d1[i]["t"])[:4]].append(pnl)
    return rs, yrs


def d1_report(name, rs, yrs):
    if len(rs) < 50:
        print(f"{name:34s} n={len(rs)} too few")
        return
    n = len(rs)
    avg = sum(rs) / n
    w = sum(1 for r in rs if r > 0)
    ypos = sum(1 for v in yrs.values() if sum(v) > 0)
    ytot = sum(1 for v in yrs.values())
    print(f"{name:34s} n={n:4d} win {w/n*100:5.1f}%  avg {avg:+7.2f}pts  "
          f"t={tstat(rs):+5.2f}  yrs+ {ypos}/{ytot}")


# ─────────── 2. intraday hour drift ───────────
def hour_drift(h1):
    by_hour = defaultdict(list)
    for b in h1:
        by_hour[b["t"].hour].append(b["c"] - b["o"])
    print(f"{'hour':>4} {'n':>5} {'mean':>8} {'t':>7}  yearly sign")
    rows = []
    for h in sorted(by_hour):
        v = by_hour[h]
        m = sum(v) / len(v)
        t = tstat(v)
        # per-year mean sign
        yr = defaultdict(list)
        for b in h1:
            if b["t"].hour == h:
                yr[str(b["t"])[:4]].append(b["c"] - b["o"])
        signs = "".join("+" if sum(x) > 0 else "-" for y, x in sorted(yr.items()))
        rows.append((h, len(v), m, t, signs))
        print(f"{h:4d} {len(v):5d} {m:+8.3f} {t:+7.2f}  {signs}")
    return rows


# ─────────── 3. tradable hour-window ───────────
def hour_window(h1, hours, label):
    """Hold long during the given broker hours only (open at start, close at end)."""
    rs = []
    yrs = defaultdict(list)
    for b in h1:
        if b["t"].hour in hours:
            pnl = b["c"] - b["o"] - SPREAD
            rs.append(pnl)
            yrs[str(b["t"])[:4]].append(pnl)
    if rs:
        n = len(rs)
        avg = sum(rs) / n
        ypos = sum(1 for v in yrs.values() if sum(v) > 0)
        print(f"{label:34s} n={n:5d} avg {avg:+7.3f}pts/bar  t={tstat(rs):+5.2f}  "
              f"total {sum(rs):+9.1f}pts  yrs+ {ypos}/{len(yrs)}")


def main():
    d1, h1 = load()
    print(f"D1 bars={len(d1)}  {d1[0]['t']} -> {d1[-1]['t']}")
    print(f"H1 bars={len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}\n")

    print("=== D1 time-series momentum (long/short by past return) ===")
    for lb in (5, 10, 20, 60, 120):
        d1_report(f"mom lookback={lb}d hold=1d", *momentum(d1, lb, 1))
    for lb in (20, 60):
        d1_report(f"mom lookback={lb}d hold=5d", *momentum(d1, lb, 5))

    print("\n=== intraday drift by broker hour (bar open->close, points) ===")
    rows = hour_drift(h1)

    print("\n=== notable windows ===")
    pos_hours = {h for h, n, m, t, s in rows if t > 1.0}
    neg_hours = {h for h, n, m, t, s in rows if t < -1.0}
    if pos_hours:
        hour_window(h1, pos_hours, f"long in hours {sorted(pos_hours)}")
    if neg_hours:
        hour_window(h1, neg_hours, f"short in hours {sorted(neg_hours)}")
    hour_window(h1, {14, 15, 16}, "long 14-16 broker (NY open)")
    hour_window(h1, {8, 9, 10}, "long 8-10 broker (London)")
    hour_window(h1, {2, 3, 4}, "long 2-4 broker (Asia)")


if __name__ == "__main__":
    main()
