#!/usr/bin/env python3
"""validate_deployed_edge.py — replay history through pdhl_edge's OWN functions.

Purpose: confirm the code that is now running live reproduces the backtested
expectancy. If this drifts from +0.46R the deployed params are wrong.
"""
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

CONTRACT = 100.0


def replay(symbol="XAUUSD", bar_limit=20000, spread=0.53):
    raw = P.mt5_connector.get_bars(symbol, "H1", bar_limit)
    h1 = P.norm(raw)
    print(f"bars: {len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}")

    days = sorted({b["t"].date() for b in h1})
    by_day = defaultdict(list)
    for b in h1:
        by_day[b["t"].date()].append(b)

    trades = []
    for i in range(1, len(days)):
        d = days[i]
        prev = days[i - 1]
        pb = by_day[prev]
        pdh = max(b["h"] for b in pb)
        pdl = min(b["l"] for b in pb)
        rng = pdh - pdl
        if rng <= 0:
            continue
        sw = P.find_sweep(h1, d, pdh, pdl, rng)
        if not sw:
            continue
        entry = sw["level"]
        if sw["dir"] == "SHORT":
            sl = entry + rng * P.CONFIG["sl_frac"]
            tp = entry - rng * P.CONFIG["tp_frac"]
        else:
            sl = entry - rng * P.CONFIG["sl_frac"]
            tp = entry + rng * P.CONFIG["tp_frac"]

        after = [b for b in by_day[d] if b["t"] > sw["bar_time"]]
        for j in range(i + 1, min(i + 3, len(days))):
            after += by_day[days[j]]
        after = after[:P.CONFIG["max_bars"] + 1]

        # fill: price must retrace to the level
        fill_i = None
        for k, b in enumerate(after):
            if (sw["dir"] == "SHORT" and b["h"] >= entry) or \
               (sw["dir"] == "LONG" and b["l"] <= entry):
                fill_i = k
                break
        if fill_i is None:
            continue
        res = after[fill_i:]
        out = None
        for b in res[1:]:
            if sw["dir"] == "SHORT":
                if b["h"] >= sl:
                    out = -1.0
                    break
                if b["l"] <= tp:
                    out = abs(tp - entry) / abs(entry - sl)
                    break
            else:
                if b["l"] <= sl:
                    out = -1.0
                    break
                if b["h"] >= tp:
                    out = abs(tp - entry) / abs(entry - sl)
                    break
        if out is None:
            continue
        # spread cost in R
        cost_r = spread / abs(entry - sl)
        trades.append({"dir": sw["dir"], "r": out - cost_r, "hour": sw["bar_time"].hour,
                       "depth": sw["depth"], "date": str(d)})

    if not trades:
        print("no trades")
        return
    n = len(trades)
    wins = [t for t in trades if t["r"] > 0]
    tot = sum(t["r"] for t in trades)
    gross_w = sum(t["r"] for t in trades if t["r"] > 0)
    gross_l = -sum(t["r"] for t in trades if t["r"] <= 0)
    avg = tot / n
    import math
    sd = math.sqrt(sum((t["r"] - avg) ** 2 for t in trades) / (n - 1)) if n > 1 else 0
    tstat = avg / (sd / math.sqrt(n)) if sd else 0

    print(f"\nn={n}  win {len(wins)/n*100:.1f}%  avgR {avg:+.3f}  "
          f"PF {gross_w/gross_l if gross_l else 0:.2f}  t={tstat:+.2f}  total {tot:+.1f}R")

    print("\nby year:")
    yr = defaultdict(list)
    for t in trades:
        yr[t["date"][:4]].append(t["r"])
    for y in sorted(yr):
        v = yr[y]
        print(f"  {y}  n={len(v):3d}  avgR {sum(v)/len(v):+.3f}")

    print("\nby killzone (hour 10-23 broker):")
    kz = [t["r"] for t in trades if 10 <= t["hour"] < 24]
    az = [t["r"] for t in trades if not (10 <= t["hour"] < 24)]
    if kz:
        print(f"  killzone n={len(kz)} avgR {sum(kz)/len(kz):+.3f}")
    if az:
        print(f"  asia     n={len(az)} avgR {sum(az)/len(az):+.3f}")

    print("\nby direction:")
    for d in ("SHORT", "LONG"):
        v = [t["r"] for t in trades if t["dir"] == d]
        if v:
            print(f"  {d} n={len(v)} avgR {sum(v)/len(v):+.3f}")

    print("\nby sweep depth:")
    for lo, hi in ((0, .05), (.05, .10), (.10, .25), (.25, 9)):
        v = [t["r"] for t in trades if lo <= t["depth"] < hi]
        if v:
            print(f"  {lo:.2f}-{hi:.2f} n={len(v):3d} avgR {sum(v)/len(v):+.3f}")


if __name__ == "__main__":
    replay(sys.argv[1] if len(sys.argv) > 1 else "XAUUSD")
