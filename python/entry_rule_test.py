#!/usr/bin/env python3
"""entry_rule_test.py — which entry actually carries the PDHL edge?

The deployed engine used a limit at the swept level. That produces 34% wins at
2:1 = breakeven. Test the entry variants honestly, with spread.
"""
import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

SPREAD = 0.53


def stats(trades, label):
    if not trades:
        print(f"{label}: none")
        return
    n = len(trades)
    tot = sum(trades)
    avg = tot / n
    sd = math.sqrt(sum((r - avg) ** 2 for r in trades) / (n - 1)) if n > 1 else 0
    t = avg / (sd / math.sqrt(n)) if sd else 0
    w = sum(1 for r in trades if r > 0)
    gw = sum(r for r in trades if r > 0)
    gl = -sum(r for r in trades if r <= 0)
    print(f"{label:34s} n={n:4d} win {w/n*100:5.1f}%  avgR {avg:+.3f}  "
          f"PF {gw/gl if gl else 0:4.2f}  t={t:+5.2f}")


def run(h1, rule):
    days = sorted({b["t"].date() for b in h1})
    by_day = defaultdict(list)
    for b in h1:
        by_day[b["t"].date()].append(b)
    rs = []
    yr = defaultdict(list)
    for i in range(1, len(days)):
        d, prev = days[i], days[i - 1]
        pb = by_day[prev]
        pdh = max(b["h"] for b in pb)
        pdl = min(b["l"] for b in pb)
        rng = pdh - pdl
        if rng <= 0:
            continue
        sw = P.find_sweep(h1, d, pdh, pdl, rng)
        if not sw:
            continue
        lvl = sw["level"]
        short = sw["dir"] == "SHORT"

        # SL/TP anchor: either at the level (original) or at entry (variant C)
        def levels(entry):
            if rule == "C":
                if short:
                    return entry + rng * .15, entry - rng * .30
                return entry - rng * .15, entry + rng * .30
            if short:
                return lvl + rng * .15, lvl - rng * .30
            return lvl - rng * .15, lvl + rng * .30

        if rule == "A":       # market at confirmation close
            entry = sw["close"]
            sl, tp = levels(entry)
            after = [b for b in by_day[d] if b["t"] > sw["bar_time"]]
            for j in range(i + 1, min(i + 3, len(days))):
                after += by_day[days[j]]
            after = after[:P.CONFIG["max_bars"] + 1]
        elif rule == "B":     # limit retest then act
            entry = lvl
            sl, tp = levels(entry)
            after = [b for b in by_day[d] if b["t"] > sw["bar_time"]]
            for j in range(i + 1, min(i + 3, len(days))):
                after += by_day[days[j]]
            after = after[:P.CONFIG["max_bars"] + 1]
            fi = next((k for k, b in enumerate(after)
                       if (short and b["h"] >= entry) or
                          (not short and b["l"] <= entry)), None)
            if fi is None:
                continue
            after = after[fi:]
        else:                 # C: market at close, entry-anchored risk
            entry = sw["close"]
            sl, tp = levels(entry)
            after = [b for b in by_day[d] if b["t"] > sw["bar_time"]]
            for j in range(i + 1, min(i + 3, len(days))):
                after += by_day[days[j]]
            after = after[:P.CONFIG["max_bars"] + 1]

        risk = abs(entry - sl)
        if risk <= 0:
            continue
        out = None
        for b in after[1:]:
            if short:
                if b["h"] >= sl:
                    out = -1.0
                    break
                if b["l"] <= tp:
                    out = abs(tp - entry) / risk
                    break
            else:
                if b["l"] <= sl:
                    out = -1.0
                    break
                if b["h"] >= tp:
                    out = abs(tp - entry) / risk
                    break
        if out is None:
            continue
        r = out - SPREAD / risk
        rs.append(r)
        yr[str(d)[:4]].append(r)
    return rs, yr


def main():
    h1 = P.norm(P.mt5_connector.get_bars("XAUUSD", "H1", 20000))
    print(f"bars {len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}\n")
    for rule, name in (("A", "A market@close, level-anchored"),
                       ("B", "B limit@level (deployed)"),
                       ("C", "C market@close, entry-anchored")):
        rs, yr = run(h1, rule)
        stats(rs, name)
        if rule == "A" and yr:
            print("   yearly:", "  ".join(f"{y}:{sum(v)/len(v):+.2f}" for y, v in sorted(yr.items())))


if __name__ == "__main__":
    main()
