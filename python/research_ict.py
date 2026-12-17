#!/usr/bin/env python3
"""research_ict.py — honest ICT/SMC concept screen on real XAUUSD H1 bars.

METHODOLOGY (defensive on purpose):
  * Intrabar ambiguity: if a bar contains BOTH the stop and the target, count the
    STOP. Never optimistically. This is what killed the earlier +0.46R claim.
  * Spread charged on every trade, expressed in R.
  * Entry at the close of the signal bar (actionable, no look-ahead).
  * Report n, win%, avgR, PF, t-stat AND per-year stability. An edge must be
    positive in a majority of years, not merely overall.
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
MAX_HOLD = 12


def load(sym="XAUUSD", n=20000):
    h1 = P.norm(P.mt5_connector.get_bars(sym, "H1", n))
    by_day = defaultdict(list)
    for b in h1:
        by_day[b["t"].date()].append(b)
    days = sorted(by_day)
    return h1, by_day, days


def resolve(after, entry, sl, tp, short):
    """Pessimistic: stop wins ties. Returns R multiple or None."""
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    for b in after:
        if short:
            hit_sl = b["h"] >= sl
            hit_tp = b["l"] <= tp
        else:
            hit_sl = b["l"] <= sl
            hit_tp = b["h"] >= tp
        if hit_sl:
            return -1.0
        if hit_tp:
            return abs(tp - entry) / risk
    # time exit at last close
    if not after:
        return None
    last = after[-1]["c"]
    mv = (entry - last) if short else (last - entry)
    return mv / risk


def report(name, rs, years):
    if len(rs) < 30:
        print(f"{name:40s} n={len(rs):4d}  (too few)")
        return None
    n = len(rs)
    avg = sum(rs) / n
    sd = math.sqrt(sum((r - avg) ** 2 for r in rs) / (n - 1)) if n > 1 else 0
    t = avg / (sd / math.sqrt(n)) if sd else 0
    w = sum(1 for r in rs if r > 0)
    gw = sum(r for r in rs if r > 0)
    gl = -sum(r for r in rs if r <= 0)
    pf = gw / gl if gl else 99
    ypos = sum(1 for y, v in years.items() if v and sum(v) / len(v) > 0)
    ytot = sum(1 for y, v in years.items() if v)
    flag = "  <<<" if (t > 2.5 and pf > 1.15 and ypos >= max(1, ytot - 1)) else ""
    print(f"{name:40s} n={n:4d} win {w/n*100:5.1f}%  avgR {avg:+.3f}  "
          f"PF {pf:4.2f}  t={t:+5.2f}  yrs {ypos}/{ytot}{flag}")
    return {"n": n, "avg": avg, "pf": pf, "t": t, "ypos": ypos, "ytot": ytot}


def collect(entries, by_day, days, i, after_n=MAX_HOLD):
    """entries: list of (entry, sl, tp, short). Resolve each, return R list."""
    d = days[i]
    after = [b for b in by_day[d] if b["t"] > entries["bar_time"]]
    for j in range(i + 1, min(i + 4, len(days))):
        after += by_day[days[j]]
    after = after[:after_n]
    return resolve(after, entries["entry"], entries["sl"], entries["tp"],
                   entries["short"])


# ───────────────────────── concepts ─────────────────────────
def c_pdhl_sweep(h1, by_day, days, tp_mult=0.30, sl_mult=0.15):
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
            sl, tp = lvl + rng * sl_mult, lvl - rng * tp_mult
        else:
            sl, tp = lvl - rng * sl_mult, lvl + rng * tp_mult
        r = collect({"bar_time": sw["bar_time"], "entry": e, "sl": sl, "tp": tp,
                     "short": short}, by_day, days, i)
        if r is None:
            continue
        r -= SPREAD / abs(e - sl)
        rs.append(r)
        yrs[str(days[i])[:4]].append(r)
    return rs, yrs


def c_pdhl_fullrange(h1, by_day, days):
    """Sweep PDH/PDL, target the OPPOSITE prev-day level (full range)."""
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
            sl = lvl + rng * 0.15
            tp = pdl
        else:
            sl = lvl - rng * 0.15
            tp = pdh
        r = collect({"bar_time": sw["bar_time"], "entry": e, "sl": sl, "tp": tp,
                     "short": short}, by_day, days, i, after_n=24)
        if r is None:
            continue
        r -= SPREAD / abs(e - sl)
        rs.append(r)
        yrs[str(days[i])[:4]].append(r)
    return rs, yrs


def c_pdhl_timeexit(h1, by_day, days, hold=6):
    """Sweep with no fixed target: exit after `hold` bars, ATR-ish stop."""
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
        sl = lvl + rng * 0.35 if short else lvl - rng * 0.35
        after = [b for b in by_day[days[i]] if b["t"] > sw["bar_time"]]
        for j in range(i + 1, min(i + 4, len(days))):
            after += by_day[days[j]]
        after = after[:hold]
        risk = abs(e - sl)
        if risk <= 0 or not after:
            continue
        # walk: stop first, else exit at final close
        out = None
        for b in after:
            if (short and b["h"] >= sl) or (not short and b["l"] <= sl):
                out = -1.0
                break
        if out is None:
            mv = (e - after[-1]["c"]) if short else (after[-1]["c"] - e)
            out = mv / risk
        out -= SPREAD / risk
        rs.append(out)
        yrs[str(days[i])[:4]].append(out)
    return rs, yrs


def c_fvg(h1, by_day, days, min_gap_atr=0.15):
    """Fair value gap: 3-bar imbalance, enter on retrace into the gap."""
    rs, yrs = [], defaultdict(list)
    for i in range(2, len(h1)):
        a, b, c = h1[i - 2], h1[i - 1], h1[i]
        # bull FVG: a.high < c.low  (gap between them)
        if a["h"] < c["l"]:
            gap_lo, gap_hi, short = a["h"], c["l"], False
        elif a["l"] > c["h"]:
            gap_lo, gap_hi, short = c["h"], a["l"], True
        else:
            continue
        gap = gap_hi - gap_lo
        d = c["t"].date()
        if d not in by_day:
            continue
        # entry: retrace to gap midpoint
        entry = (gap_lo + gap_hi) / 2
        later = [x for x in h1[i + 1:] if x["t"].date() == d][:MAX_HOLD]
        if not later:
            continue
        filled = next((x for x in later
                       if (short and x["h"] >= entry) or
                          (not short and x["l"] <= entry)), None)
        if filled is None:
            continue
        k = later.index(filled)
        risk = gap
        sl = entry + risk if short else entry - risk
        tp = entry - risk * 2 if short else entry + risk * 2
        rest = later[k + 1:]
        r = resolve(rest, entry, sl, tp, short)
        if r is None:
            continue
        r -= SPREAD / risk
        rs.append(r)
        yrs[str(d)[:4]].append(r)
    return rs, yrs


def c_orb(h1, by_day, days, session_lo=10, session_hi=17):
    """NY-session range breakout of the pre-session range."""
    rs, yrs = [], defaultdict(list)
    for i in range(1, len(days)):
        bs = by_day[days[i]]
        pre = [b for b in bs if b["t"].hour < session_lo]
        post = [b for b in bs if b["t"].hour >= session_lo]
        if len(pre) < 4 or not post:
            continue
        rh = max(b["h"] for b in pre)
        rl = min(b["l"] for b in pre)
        rng = rh - rl
        if rng <= 0:
            continue
        brk = None
        for b in post:
            if b["c"] > rh:
                brk = ("LONG", b)
                break
            if b["c"] < rl:
                brk = ("SHORT", b)
                break
        if not brk:
            continue
        side, bar = brk
        short = side == "SHORT"
        entry = bar["c"]
        sl = rl if short else rh
        tp = entry - rng * 1.0 if short else entry + rng * 1.0
        k = bs.index(bar)
        r = resolve(bs[k + 1:k + 1 + MAX_HOLD], entry, sl, tp, short)
        if r is None:
            continue
        r -= SPREAD / abs(entry - sl)
        rs.append(r)
        yrs[str(days[i])[:4]].append(r)
    return rs, yrs


def c_trend_pullback(h1, by_day, days, ema_n=50):
    """Trend continuation: EMA50 + pullback to prior bar extreme."""
    ema = []
    k = 2 / (ema_n + 1)
    cur = h1[0]["c"]
    for b in h1:
        cur = b["c"] * k + cur * (1 - k)
        ema.append(cur)
    idx = {b["t"]: j for j, b in enumerate(h1)}
    rs, yrs = [], defaultdict(list)
    for i in range(ema_n + 2, len(h1) - 1):
        b, prev = h1[i], h1[i - 1]
        up = b["c"] > ema[i]
        # pullback: buy when previous bar was down and price above EMA
        if up and prev["c"] < prev["o"] and b["c"] > b["o"] and b["l"] > ema[i]:
            short = False
        elif (not up) and prev["c"] > prev["o"] and b["c"] < b["o"] and b["h"] < ema[i]:
            short = True
        else:
            continue
        entry = b["c"]
        atr = abs(b["h"] - b["l"])
        if atr <= 0:
            continue
        sl = entry - atr if not short else entry + atr
        tp = entry + atr * 2 if not short else entry - atr * 2
        d = b["t"].date()
        later = [x for x in h1[i + 1:] if x["t"].date() == d][:MAX_HOLD]
        r = resolve(later, entry, sl, tp, short)
        if r is None:
            continue
        r -= SPREAD / atr
        rs.append(r)
        yrs[str(d)[:4]].append(r)
    return rs, yrs


def main():
    h1, by_day, days = load()
    print(f"XAUUSD H1  bars={len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}  "
          f"days={len(days)}  spread={SPREAD}\n")
    print("Pessimistic intrabar (stop wins ties), spread charged, entry at bar close\n")

    report("PDHL sweep 2:1 (tp .30 sl .15)", *c_pdhl_sweep(h1, by_day, days))
    report("PDHL sweep 1:1 (tp .30 sl .30)", *c_pdhl_sweep(h1, by_day, days, .30, .30))
    report("PDHL sweep 4:1 (tp .60 sl .15)", *c_pdhl_sweep(h1, by_day, days, .60, .15))
    report("PDHL sweep -> opposite level", *c_pdhl_fullrange(h1, by_day, days))
    report("PDHL sweep time-exit 6 bars", *c_pdhl_timeexit(h1, by_day, days, 6))
    report("PDHL sweep time-exit 12 bars", *c_pdhl_timeexit(h1, by_day, days, 12))
    report("FVG retrace 2:1", *c_fvg(h1, by_day, days))
    report("NY range breakout 1:1", *c_orb(h1, by_day, days))
    report("EMA50 pullback 2:1", *c_trend_pullback(h1, by_day, days))


if __name__ == "__main__":
    main()
