#!/usr/bin/env python3
"""controls.py — is the harness biased, or are these strategies genuinely dead?

Three controls:
  1. RANDOM baseline with identical SL/TP geometry. Expectation ≈ -spread/R only.
     If random comes out much worse than that, the harness has a pessimistic bias.
  2. REVERSED PDHL sweep: trade the opposite side of the same signal. If reversal
     is -0.08R, the mirror should be ≈ +0.08R minus costs. Tells us whether the
     concept is anti-predictive (which is still an edge, traded backwards).
  3. BREAKOUT continuation: close beyond PDH/PDL → trade WITH the break.
"""
from __future__ import annotations

import math
import random
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P
from research_ict import load, report, resolve, SPREAD, MAX_HOLD


def random_baseline(h1, by_day, days, sl_pts=11.0, tp_pts=22.0, trials=6000):
    random.seed(7)
    rs = []
    for _ in range(trials):
        i = random.randrange(1, len(days))
        d = days[i]
        bs = [b for b in by_day[d]]
        if len(bs) < 6:
            continue
        k = random.randrange(0, len(bs) - 2)
        bar = bs[k]
        short = random.random() < 0.5
        entry = bar["c"]
        sl = entry + sl_pts if short else entry - sl_pts
        tp = entry - tp_pts if short else entry + tp_pts
        after = bs[k + 1:k + 1 + MAX_HOLD]
        r = resolve(after, entry, sl, tp, short)
        if r is None:
            continue
        rs.append(r - SPREAD / sl_pts)
    return rs


def pdhl_sweep(h1, by_day, days, mirror=False, sl_mult=.15, tp_mult=.30, hold=MAX_HOLD):
    rs, yrs = [], defaultdict(list)
    for i in range(1, len(days)):
        pb = by_day[days[i - 1]]
        pdh = max(b["h"] for b in pb)
        pdl = min(b["l"] for b in pb)
        rng = pdh - pdl
        if rng <= 0:
            continue
        sw = P.find_sweep(h1, days[i], pdh, pdl, rng)
        if not sw:
            continue
        e = sw["close"]
        short = (sw["dir"] == "SHORT")
        if mirror:
            short = not short
        lvl = sw["level"]
        if short:
            sl, tp = lvl + rng * sl_mult, lvl - rng * tp_mult
        else:
            sl, tp = lvl - rng * sl_mult, lvl + rng * tp_mult
        after = [b for b in by_day[days[i]] if b["t"] > sw["bar_time"]]
        for j in range(i + 1, min(i + 4, len(days))):
            after += by_day[days[j]]
        r = resolve(after[:hold], e, sl, tp, short)
        if r is None:
            continue
        r -= SPREAD / abs(e - sl)
        rs.append(r)
        yrs[str(days[i])[:4]].append(r)
    return rs, yrs


def breakout(h1, by_day, days, sl_mult=.15, tp_mult=.30, hold=MAX_HOLD):
    """Close beyond prev-day level → trade WITH the break (continuation)."""
    rs, yrs = [], defaultdict(list)
    for i in range(1, len(days)):
        pb = by_day[days[i - 1]]
        pdh = max(b["h"] for b in pb)
        pdl = min(b["l"] for b in pb)
        rng = pdh - pdl
        if rng <= 0:
            continue
        bs = by_day[days[i]]
        sig = None
        for b in bs:
            if b["c"] > pdh:
                sig = ("LONG", b, pdh)
                break
            if b["c"] < pdl:
                sig = ("SHORT", b, pdl)
                break
        if not sig:
            continue
        side, bar, lvl = sig
        short = side == "SHORT"
        e = bar["c"]
        if short:
            sl, tp = lvl + rng * sl_mult, lvl - rng * tp_mult
        else:
            sl, tp = lvl - rng * sl_mult, lvl + rng * tp_mult
        after = [b for b in bs if b["t"] > bar["t"]]
        for j in range(i + 1, min(i + 4, len(days))):
            after += by_day[days[j]]
        r = resolve(after[:hold], e, sl, tp, short)
        if r is None:
            continue
        r -= SPREAD / abs(e - sl)
        rs.append(r)
        yrs[str(days[i])[:4]].append(r)
    return rs, yrs


def main():
    h1, by_day, days = load()
    print(f"bars={len(h1)} days={len(days)}  spread={SPREAD}\n")
    print("--- CONTROL 1: random entries, same geometry (sl 11pt / tp 22pt) ---")
    random.seed(7)
    rb = random_baseline(h1, by_day, days)
    n = len(rb)
    avg = sum(rb) / n
    sd = math.sqrt(sum((r - avg) ** 2 for r in rb) / (n - 1))
    print(f"random n={n} avgR {avg:+.4f}  t={avg/(sd/math.sqrt(n)):+.2f}  "
          f"expected ≈ {-SPREAD/11.0:+.3f}")
    print("   (if avgR ≈ expected, harness is unbiased)\n")

    print("--- CONTROL 2: PDHL sweep as-deployed vs MIRRORED ---")
    report("PDHL sweep (as deployed)", *pdhl_sweep(h1, by_day, days))
    report("PDHL sweep MIRRORED", *pdhl_sweep(h1, by_day, days, mirror=True))
    print()
    print("--- CONTROL 3: breakout continuation ---")
    report("PDHL breakout continuation", *breakout(h1, by_day, days))
    report("PDHL breakout 1:1", *breakout(h1, by_day, days, .30, .30))


if __name__ == "__main__":
    main()
