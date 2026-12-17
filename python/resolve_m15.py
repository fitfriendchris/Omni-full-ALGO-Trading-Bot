#!/usr/bin/env python3
"""resolve_m15.py — H1 signals resolved with M15 precision (no intrabar guessing).

The H1-only tests couldn't tell whether a stop or a target was touched first
inside a bar, so they had to assume the worst. That assumption is what turned
the PDHL sweep negative. This version detects on H1 but walks M15 bars in order,
so fill order is observed rather than assumed. Spread still charged.
"""
from __future__ import annotations

import math
import sys
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

SPREAD = 0.53


def load(sym="XAUUSD"):
    h1 = P.norm(P.mt5_connector.get_bars(sym, "H1", 20000))
    m15 = P.norm(P.mt5_connector.get_bars(sym, "M15", 100000))
    print(f"H1  bars={len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}")
    print(f"M15 bars={len(m15)}  {m15[0]['t']} -> {m15[-1]['t']}")
    return h1, m15


def resolve_m15(m15, times, start_t, entry, sl, tp, short, hold_min=720):
    """Walk M15 bars after start_t. Returns R or None."""
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    i = bisect_right(times, start_t)
    limit = None
    if hold_min:
        from datetime import timedelta
        limit = start_t + timedelta(minutes=hold_min)
    for j in range(i, len(m15)):
        b = m15[j]
        if limit and b["t"] > limit:
            mv = (entry - b["o"]) if short else (b["o"] - entry)
            return mv / risk
        if short:
            if b["h"] >= sl:
                return -1.0
            if b["l"] <= tp:
                return abs(tp - entry) / risk
        else:
            if b["l"] <= sl:
                return -1.0
            if b["h"] >= tp:
                return abs(tp - entry) / risk
    return None


def report(name, rs, years=None):
    if len(rs) < 25:
        print(f"{name:42s} n={len(rs):4d}  (too few)")
        return
    n = len(rs)
    avg = sum(rs) / n
    sd = math.sqrt(sum((r - avg) ** 2 for r in rs) / (n - 1)) if n > 1 else 0
    t = avg / (sd / math.sqrt(n)) if sd else 0
    w = sum(1 for r in rs if r > 0)
    gw = sum(r for r in rs if r > 0)
    gl = -sum(r for r in rs if r <= 0)
    pf = gw / gl if gl else 99
    ytxt = ""
    if years:
        ypos = sum(1 for v in years.values() if v and sum(v) / len(v) > 0)
        ytxt = f"  yrs {ypos}/{sum(1 for v in years.values() if v)}"
        ytxt += "  " + " ".join(f"{y}:{sum(v)/len(v):+.2f}"
                                for y, v in sorted(years.items()))
    sig = "  <<< CANDIDATE" if (t > 2.5 and pf > 1.15) else ""
    print(f"{name:42s} n={n:4d} win {w/n*100:5.1f}%  avgR {avg:+.3f}  "
          f"PF {pf:4.2f}  t={t:+5.2f}{ytxt}{sig}")


def main():
    h1, m15 = load()
    times = [b["t"] for b in m15]
    by_day = defaultdict(list)
    for b in h1:
        by_day[b["t"].date()].append(b)
    days = sorted(by_day)
    print()

    # ---- PDHL sweep, M15-resolved ----
    for label, tpm, slm, hold in (
        ("PDHL sweep 2:1  (tp .30 sl .15)", .30, .15, 720),
        ("PDHL sweep 1:1  (tp .30 sl .30)", .30, .30, 720),
        ("PDHL sweep 1.5:1 (tp .45 sl .30)", .45, .30, 720),
        ("PDHL sweep no-TP hold 12h", None, .30, 720),
        ("PDHL sweep no-TP hold 24h", None, .30, 1440),
    ):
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
            short = sw["dir"] == "SHORT"
            lvl = sw["level"]
            if short:
                sl = lvl + rng * slm
                tp = lvl - rng * (tpm or 99)
            else:
                sl = lvl - rng * slm
                tp = lvl + rng * (tpm or 99)
            r = resolve_m15(m15, times, sw["bar_time"], e, sl, tp, short, hold)
            if r is None:
                continue
            r -= SPREAD / abs(e - sl)
            rs.append(r)
            yrs[str(days[i])[:4]].append(r)
        report(label, rs, yrs)

    # ---- breakout continuation, M15-resolved ----
    for label, tpm, slm in (("PDHL breakout 2:1", .30, .15),
                            ("PDHL breakout 1:1", .30, .30)):
        rs, yrs = [], defaultdict(list)
        for i in range(1, len(days)):
            pb = by_day[days[i - 1]]
            pdh = max(b["h"] for b in pb)
            pdl = min(b["l"] for b in pb)
            rng = pdh - pdl
            if rng <= 0:
                continue
            sig = None
            for b in by_day[days[i]]:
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
                sl, tp = lvl + rng * slm, lvl - rng * tpm
            else:
                sl, tp = lvl - rng * slm, lvl + rng * tpm
            r = resolve_m15(m15, times, bar["t"], e, sl, tp, short, 720)
            if r is None:
                continue
            r -= SPREAD / abs(e - sl)
            rs.append(r)
            yrs[str(days[i])[:4]].append(r)
        report(label, rs, yrs)


if __name__ == "__main__":
    main()
