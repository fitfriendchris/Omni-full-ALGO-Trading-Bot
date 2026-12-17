#!/usr/bin/env python3
"""momentum_grid.py — stress-test D1 time-series momentum on gold.

A single (60d, 5d) result with t=2.97 is a hypothesis, not an edge. An edge must:
  * work across a BROAD plateau of parameters, not one lucky cell
  * be positive in most years
  * survive realistic costs
  * show an acceptable drawdown, not just a good average
  * survive a "long-only vs long-short" decomposition
"""
from __future__ import annotations

import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

SPREAD = 0.53  # per round trip, points


def stats(xs):
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    t = m / (sd / math.sqrt(n)) if sd else 0.0
    w = sum(1 for x in xs if x > 0)
    eq, peak, dd = 0.0, 0.0, 0.0
    for x in xs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"n": n, "mean": m, "t": t, "win": w / n * 100, "dd": dd, "total": eq}


def run(d1, lb, hold, long_only=False, cost=SPREAD):
    rs, yrs = [], defaultdict(list)
    for i in range(lb, len(d1) - hold):
        past = d1[i]["c"] - d1[i - lb]["c"]
        if past == 0:
            continue
        pos = 1 if past > 0 else -1
        if long_only and pos < 0:
            continue
        pnl = (d1[i + hold]["c"] - d1[i]["c"]) * pos - cost
        rs.append(pnl)
        yrs[str(d1[i]["t"])[:4]].append(pnl)
    return rs, yrs


def main():
    d1 = P.norm(P.mt5_connector.get_bars("XAUUSD", "D1", 2000))
    print(f"D1 bars={len(d1)}  {d1[0]['t'].date()} -> {d1[-1]['t'].date()}")
    print(f"gold went {d1[0]['c']:.0f} -> {d1[-1]['c']:.0f} "
          f"({(d1[-1]['c']/d1[0]['c']-1)*100:+.0f}%)\n")

    print("=== parameter grid: avg points per trade (hold in days) ===")
    print(f"{'lb':>5} " + "".join(f"{'h'+str(h):>10}" for h in (1, 3, 5, 10, 20)))
    for lb in (10, 20, 30, 40, 60, 90, 120, 180):
        row = f"{lb:>5} "
        for hold in (1, 3, 5, 10, 20):
            rs, _ = run(d1, lb, hold)
            s = stats(rs)
            row += f"{s['mean']:>10.2f}" if s else f"{'-':>10}"
        print(row)

    print("\n=== t-stat grid (must be broadly positive, not one spike) ===")
    print(f"{'lb':>5} " + "".join(f"{'h'+str(h):>9}" for h in (1, 3, 5, 10, 20)))
    for lb in (10, 20, 30, 40, 60, 90, 120, 180):
        row = f"{lb:>5} "
        for hold in (1, 3, 5, 10, 20):
            rs, _ = run(d1, lb, hold)
            s = stats(rs)
            row += f"{s['t']:>9.2f}" if s else f"{'-':>9}"
        print(row)

    print("\n=== detail: 60d lookback / 5d hold ===")
    for lo in (False, True):
        rs, yrs = run(d1, 60, 5, long_only=lo)
        s = stats(rs)
        tag = "long-only" if lo else "long/short"
        print(f"{tag:12s} n={s['n']} mean {s['mean']:+.2f}pts  win {s['win']:.1f}%  "
              f"t={s['t']:+.2f}  total {s['total']:+.0f}pts  maxDD {s['dd']:.0f}pts")
        pos = sum(1 for v in yrs.values() if sum(v) > 0)
        print(f"   per-year: " + "  ".join(
            f"{y}:{sum(v):+.0f}" for y, v in sorted(yrs.items())) + f"   ({pos}/{len(yrs)} positive)")

    print("\n=== detail: 120d lookback / 5d hold ===")
    rs, yrs = run(d1, 120, 5)
    s = stats(rs)
    print(f"long/short  n={s['n']} mean {s['mean']:+.2f}pts  win {s['win']:.1f}%  "
          f"t={s['t']:+.2f}  maxDD {s['dd']:.0f}pts")
    print("   per-year: " + "  ".join(f"{y}:{sum(v):+.0f}" for y, v in sorted(yrs.items())))

    print("\n=== cost sensitivity: 60d/5d long-only, spread charged per trade ===")
    for c in (0.0, 0.53, 2.0, 5.0):
        rs, _ = run(d1, 60, 5, long_only=True, cost=c)
        s = stats(rs)
        print(f"   cost {c:>4.2f}pts -> mean {s['mean']:+.2f}pts  t={s['t']:+.2f}")


if __name__ == "__main__":
    main()
