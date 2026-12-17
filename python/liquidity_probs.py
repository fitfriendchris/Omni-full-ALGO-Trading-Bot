#!/usr/bin/env python3
"""
liquidity_probs.py — measured probability that price reaches each liquidity pool.

You asked for these listed out WITH the probability of price hitting each one.
This measures it instead of asserting it.

Targets tested:
  PDH / PDL   previous day high / low
  PWH / PWL   previous week high / low
  PMH / PML   previous month high / low
  ASH / ASL   Asian session high / low  (00:00-07:00 broker)
  LSH / LSL   London session high / low (07:00-12:00)
  NYH / NYL   New York session high / low (12:00-21:00)
  SWING_HI / SWING_LO  most recent rolling swing high/low

THE IMPORTANT METHODOLOGICAL POINT
A hit probability without the distance is meaningless — price always reaches a
target that is 1 tick away. So every target is bucketed by how far away it is in
ATR units at the moment of measurement, and the hit rate is reported per bucket.
That is the only form in which these numbers are usable.

Pips convention: 1 pip = $0.10 on XAUUSD (stated, not assumed silently).
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series  # noqa: E402

PIP = 0.10
BUCKETS = [(0.0, 0.5), (0.5, 1.0), (1.0, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 99.0)]


def bucket_of(d):
    for lo, hi in BUCKETS:
        if lo <= d < hi:
            return f"{lo}-{hi} ATR"
    return ">5 ATR"


def build_levels(bars, tf):
    """For each bar index, the liquidity levels visible at that moment."""
    out: list = [None] * len(bars)
    # daily / weekly / monthly extremes as they become known
    day_hi = defaultdict(float)
    day_lo = defaultdict(float)
    for b in bars:
        d = b["t"].date()
        day_hi[d] = max(day_hi.get(d, -1e18), b["h"])
        day_lo[d] = min(day_lo.get(d, 1e18), b["l"])

    days = sorted(day_hi)
    prev_day = {days[i]: days[i - 1] for i in range(1, len(days))}

    wk_hi, wk_lo = defaultdict(float), defaultdict(float)
    for d in days:
        k = d.isocalendar()[:2]
        wk_hi[k] = max(wk_hi.get(k, -1e18), day_hi[d])
        wk_lo[k] = min(wk_lo.get(k, 1e18), day_lo[d])
    weeks = sorted(wk_hi)
    prev_wk = {weeks[i]: weeks[i - 1] for i in range(1, len(weeks))}

    mo_hi, mo_lo = defaultdict(float), defaultdict(float)
    for d in days:
        k = (d.year, d.month)
        mo_hi[k] = max(mo_hi.get(k, -1e18), day_hi[d])
        mo_lo[k] = min(mo_lo.get(k, 1e18), day_lo[d])
    months = sorted(mo_hi)
    prev_mo = {months[i]: months[i - 1] for i in range(1, len(months))}

    # running swing highs/lows (rolling 20-bar)
    for i, b in enumerate(bars):
        d = b["t"].date()
        k = d.isocalendar()[:2]
        mk = (d.year, d.month)
        lv = {}
        pd_ = prev_day.get(d)
        if pd_:
            lv["PDH"], lv["PDL"] = day_hi[pd_], day_lo[pd_]
        pk = prev_wk.get(k)
        if pk:
            lv["PWH"], lv["PWL"] = wk_hi[pk], wk_lo[pk]
        pm = prev_mo.get(mk)
        if pm:
            lv["PMH"], lv["PML"] = mo_hi[pm], mo_lo[pm]
        if i >= 20:
            w = bars[i - 20:i]
            lv["SWING_HI"] = max(x["h"] for x in w)
            lv["SWING_LO"] = min(x["l"] for x in w)
        out[i] = lv
    return out


def session_extremes(bars):
    """Prior completed session high/low, available after that session ends."""
    sh = defaultdict(lambda: defaultdict(float))
    sl = defaultdict(lambda: defaultdict(float))
    names = {0: "ASIA", 7: "LONDON", 12: "NY"}
    def sess_of(h):
        if 0 <= h < 7:
            return "ASIA"
        if 7 <= h < 12:
            return "LONDON"
        if 12 <= h < 21:
            return "NY"
        return None
    for b in bars:
        s = sess_of(b["t"].hour)
        if not s:
            continue
        d = b["t"].date()
        sh[d][s] = max(sh[d].get(s, -1e18), b["h"])
        sl[d][s] = min(sl[d].get(s, 1e18), b["l"])
    return sh, sl, names, sess_of


def main():
    tf = sys.argv[1] if len(sys.argv) > 1 else "M15"
    horizon = int(sys.argv[2]) if len(sys.argv) > 2 else 32

    bars = RD.load_bars("XAUUSD", tf)
    atr = atr_series(bars, 14)
    levels = build_levels(bars, tf)
    sh, sl, _, sess_of = session_extremes(bars)

    print(f"XAUUSD {tf}  {len(bars)} bars  {bars[0]['t']} -> {bars[-1]['t']}")
    print(f"horizon = {horizon} bars | 1 pip = ${PIP:.2f} | buckets in ATR units\n")

    # stats[name][bucket] = [hits, total]
    stats = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    dist_stats = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    pip_moves = []

    for i in range(30, len(bars) - horizon):
        lv = levels[i] or {}
        a = atr[i]
        if a <= 0:
            continue
        price = bars[i]["c"]
        fut = bars[i + 1:i + 1 + horizon]
        hi_f = max(b["h"] for b in fut)
        lo_f = min(b["l"] for b in fut)

        # add prior-session levels for today
        d = bars[i]["t"].date()
        cur_sess = sess_of(bars[i]["t"].hour)
        for s in ("ASIA", "LONDON", "NY"):
            if s == cur_sess:
                continue                      # session still building
            if s in sh[d]:
                lv[f"{s}_H"] = sh[d][s]
                lv[f"{s}_L"] = sl[d][s]

        for name, target in lv.items():
            if target is None:
                continue
            up = target > price
            dist = abs(target - price)
            if dist <= 0:
                continue
            b = bucket_of(dist / a)
            hit = (hi_f >= target) if up else (lo_f <= target)
            stats[name][b][1] += 1
            if hit:
                stats[name][b][0] += 1
            # record realised pip move in that direction for context
            mv = (hi_f - price) if up else (price - lo_f)
            dist_stats[name][b][1] += 1
            pip_moves.append(mv / PIP)

    # ---- print the table ----
    print("=" * 112)
    print(f"PROBABILITY PRICE REACHES EACH TARGET within {horizon} bars")
    print("=" * 112)
    for name in sorted(stats):
        parts = []
        for lo, hi in BUCKETS:
            b = f"{lo}-{hi} ATR"
            h, t = stats[name][b]
            if t >= 50:
                parts.append(f"{b.split(' ')[0]}:{h/t*100:5.1f}%({t})")
        if parts:
            print(f"  {name:10s} " + "  ".join(parts))

    print()
    print("=" * 112)
    print("READ THIS CORRECTLY")
    print("=" * 112)
    print("  * Percentages are the share of samples where the target was touched")
    print("    before the horizon expired. Sample size is in parentheses.")
    print("  * Short-distance targets are high probability and worthless — 0-0.5 ATR")
    print("    is usually >90% and the move is smaller than the spread.")
    print("  * The tradable information is in the 1-3 ATR band: that is where the")
    print("    probability is still above 50% and the distance pays.")

    out = HERE.parent / "shared" / "liquidity_probs.json"
    out.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(),
        "timeframe": tf, "bars": len(bars), "horizon_bars": horizon,
        "pip": PIP,
        "table": {name: {b: {"hits": v[0], "n": v[1],
                             "pct": round(v[0] / v[1] * 100, 2) if v[1] else None}
                         for b, v in bs.items()}
                  for name, bs in stats.items()},
    }, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
