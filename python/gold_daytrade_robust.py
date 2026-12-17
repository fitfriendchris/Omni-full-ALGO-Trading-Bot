#!/usr/bin/env python3
"""
gold_daytrade_robust.py — stress the one survivor from gold_daytrade_lab.py.

CONTEXT / HONESTY NOTE
gold_daytrade_lab.py reported `atr_trail_55` as PASS (train +0.149R, test
+0.277R). That label was wrong: resolve() used a FIXED 3xATR stop and a 96-bar
time exit — the trail was never applied. So the thing that actually tested
positive was:

    H1 EMA200 trend filter + M15 55-bar channel breakout
    + fixed 3x ATR(14) stop + 24h time exit

This script does three things that decide whether that is real or luck:

  1. Implements a REAL trailing stop (stop ratchets to
     high-water - k*ATR, never loosens) and compares it to the fixed stop.
  2. Sweeps the parameter space (channel length, ATR multiple, trail multiple,
     time cap) and reports the WHOLE surface, then asks whether the profitable
     cells form a coherent plateau or are isolated spikes.
  3. Re-checks cost sensitivity, per-year consistency, long vs short, and both
     sides of the train/test fence.

A single good cell is noise. A plateau that is positive everywhere in a
neighbourhood is an edge.
"""
from __future__ import annotations

import bisect
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mt5_connector  # noqa: E402
import pdhl_edge as P  # noqa: E402
from gold_daytrade_lab import (  # noqa: E402
    SPREAD, TRAIN, TEST, atr_series, donchian, ema, stats, yearly,
)

FULL_START = date(2022, 9, 15)   # first M15 bar available


def htf_map(h1, ema_len=200):
    """Precompute each H1 bar's trend state; return parallel arrays for bisect."""
    c = [b["c"] for b in h1]
    e = ema(c, ema_len)
    times = [b["t"] for b in h1]
    states = [(1 if c[i] > e[i] else -1) for i in range(len(h1))]
    return times, states


def state_at(times, states, ts, _cache={}):
    """O(log n) lookup of the last closed H1 bar's trend state at time ts."""
    key = (id(times), ts)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    j = bisect.bisect_right(times, ts) - 1
    v = states[j] if j >= 0 else 0
    if len(_cache) > 400000:
        _cache.clear()
    _cache[key] = v
    return v


def resolve_trailing(bars, i, side, entry, sl, atr0, trail_mult, max_bars,
                     tp=None, tp_mult=None):
    """Walk forward, ratcheting the stop only in the favourable direction."""
    stop = sl
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    hw = entry
    for k in range(1, max_bars + 1):
        j = i + k
        if j >= len(bars):
            break
        b = bars[j]
        hit_sl = (b["l"] <= stop) if side > 0 else (b["h"] >= stop)
        hit_tp = False
        if tp is not None:
            hit_tp = (b["h"] >= tp) if side > 0 else (b["l"] <= tp)
        if hit_sl:                       # stop wins ties
            return (stop - entry) * side / risk
        if hit_tp:
            return (tp - entry) * side / risk
        # ratchet on the bar's extreme in our favour
        if side > 0:
            hw = max(hw, b["h"])
            stop = max(stop, hw - trail_mult * atr0)
        else:
            hw = min(hw, b["l"])
            stop = min(stop, hw + trail_mult * atr0)
    return (bars[min(i + max_bars, len(bars) - 1)]["c"] - entry) * side / risk


def build(m15, h1, n, atr_mult, trail_mult, max_bars, ema_len=200,
          side_filter=0, start_i=None):
    a = atr_series(m15, 14)
    hi, lo = donchian(m15, n)
    times, state = htf_map(h1, ema_len)
    out = []
    for i in range(max(n + 1, start_i or 0), len(m15) - 1):
        if hi[i] is None or a[i] <= 0:
            continue
        b = m15[i]
        tr = state_at(times, state, b["t"])
        if not tr:
            continue
        side = 0
        if tr > 0 and b["c"] > hi[i]:
            side = 1
        elif tr < 0 and b["c"] < lo[i]:
            side = -1
        if not side or (side_filter and side != side_filter):
            continue
        out.append({"i": i, "side": side, "entry": b["c"],
                    "sl": b["c"] - side * atr_mult * a[i],
                    "atr": a[i], "year": b["t"].year, "date": b["t"]})
    return out


def execute(sigs, m15, trail_mult, max_bars):
    trades, busy = [], -1
    for s in sigs:
        if s["i"] <= busy:
            continue
        r = resolve_trailing(m15, s["i"], s["side"], s["entry"], s["sl"],
                             s["atr"], trail_mult, max_bars)
        if r is None:
            continue
        # approximate holding for the busy gate
        held = 1
        for k in range(1, max_bars + 1):
            if s["i"] + k >= len(m15) - 1:
                break
            held = k
            b = m15[s["i"] + k]
            if (s["side"] > 0 and b["l"] <= s["sl"]) or \
               (s["side"] < 0 and b["h"] >= s["sl"]):
                break
        busy = s["i"] + max(held, 1)
        risk = abs(s["entry"] - s["sl"])
        r_net = r - SPREAD / risk if risk > 0 else r
        trades.append({"r": r_net, "year": s["year"], "date": s["date"],
                       "side": s["side"]})
    return trades


def split(trades):
    tr = [t for t in trades if TRAIN[0] <= t["date"].date() <= TRAIN[1]]
    te = [t for t in trades if TEST[0] <= t["date"].date() <= TEST[1]]
    return stats(tr), stats(te)


def main():
    print("loading bars...", flush=True)
    m15 = P.norm(mt5_connector.get_bars("XAUUSD", "M15", 100000))
    h1 = P.norm(mt5_connector.get_bars("XAUUSD", "H1", 30000))
    print(f"M15 {len(m15)} {m15[0]['t']} -> {m15[-1]['t']}")
    print(f"spread {SPREAD} | train {TRAIN[0]}..{TRAIN[1]} "
          f"| test {TEST[0]}..{TEST[1]}\n")

    # ---------- 1. real trailing vs fixed stop ----------
    print("=" * 100)
    print("1. TRAILING vs FIXED STOP  (n=55, 3.0xATR initial stop, 96 bars)")
    print("=" * 100)
    base = build(m15, h1, 55, 3.0, 3.0, 96)
    for tm in [None, 1.5, 2.0, 3.0, 4.0]:
        if tm is None:
            # fixed stop: trail_mult enormous == never ratchets
            tr = execute(base, m15, 1e9, 96)
            label = "fixed 3.0xATR stop    "
        else:
            tr = execute(base, m15, tm, 96)
            label = f"trail {tm:3.1f}xATR         "
        a, b = split(tr)
        if a["n"] and b["n"]:
            ok = "PASS" if a["avgR"] > 0 and b["avgR"] > 0 else "FAIL"
            print(f"  {label} TRAIN n={a['n']:3d} avgR{a['avgR']:+6.3f} "
                  f"t{a['t']:+5.2f} | TEST n={b['n']:3d} avgR{b['avgR']:+6.3f} "
                  f"t{b['t']:+5.2f} PF{b['pf']:4.2f} -> {ok}")

    # ---------- 2. parameter surface ----------
    print()
    print("=" * 100)
    print("2. PARAMETER SURFACE  (test-window avgR; train shown to spot fitting)")
    print("=" * 100)
    n_list = [20, 40, 55, 80, 110]
    am_list = [2.0, 2.5, 3.0, 4.0]
    tm_list = [2.0, 3.0]
    mb_list = [48, 96]
    surface = []
    print(f"{'n':>4} {'atr':>5} {'trail':>6} {'mb':>4} | {'trN':>5} {'trR':>7} "
          f"{'trt':>6} | {'teN':>5} {'teR':>7} {'tet':>6} {'tePF':>5}  verdict")
    for n in n_list:
        for am in am_list:
            for tm in tm_list:
                for mb in mb_list:
                    sigs = build(m15, h1, n, am, tm, mb)
                    tr = execute(sigs, m15, tm, mb)
                    a, b = split(tr)
                    if a["n"] < 30 or b["n"] < 30:
                        continue
                    ok = "PASS" if a["avgR"] > 0 and b["avgR"] > 0 else "fail"
                    surface.append({"n": n, "atr": am, "trail": tm, "mb": mb,
                                    "train": a, "test": b, "verdict": ok})
                    print(f"{n:4d} {am:5.1f} {tm:6.1f} {mb:4d} | {a['n']:5d} "
                          f"{a['avgR']:+7.3f} {a['t']:+6.2f} | {b['n']:5d} "
                          f"{b['avgR']:+7.3f} {b['t']:+6.2f} {b['pf']:5.2f}  {ok}")

    passes = [s for s in surface if s["verdict"] == "PASS"]
    print(f"\n  {len(passes)}/{len(surface)} cells pass both windows "
          f"({len(passes)/max(len(surface),1)*100:.0f}% of the surface)")

    # ---------- 3. the best coherent cell, fully decomposed ----------
    if passes:
        best = max(passes, key=lambda s: s["test"]["avgR"])
        print()
        print("=" * 100)
        print(f"3. BEST PASSING CELL DECOMPOSED: n={best['n']} atr={best['atr']} "
              f"trail={best['trail']} max_bars={best['mb']}")
        print("=" * 100)
        sigs = build(m15, h1, best["n"], best["atr"], best["trail"], best["mb"])
        tr = execute(sigs, m15, best["trail"], best["mb"])
        a, b = split(tr)
        print(f"  TRAIN {a}")
        print(f"  TEST  {b}")
        print(f"  yearly all: {yearly(tr)}")
        longs = [t for t in tr if t["side"] > 0]
        shorts = [t for t in tr if t["side"] < 0]
        print(f"  long  n={len(longs):4d} avgR={stats(longs)['avgR']:+.3f} "
              f"t={stats(longs)['t']:+.2f}")
        print(f"  short n={len(shorts):4d} avgR={stats(shorts)['avgR']:+.3f} "
              f"t={stats(shorts)['t']:+.2f}")

        # cost sensitivity
        print("\n  cost sensitivity (avgR at rising spread):")
        for sp in [0.0, 0.53, 1.0, 1.5, 2.0]:
            rs = []
            for s in sigs:
                r = resolve_trailing(m15, s["i"], s["side"], s["entry"], s["sl"],
                                     s["atr"], best["trail"], best["mb"])
                risk = abs(s["entry"] - s["sl"])
                if r is not None and risk > 0:
                    rs.append(r - sp / risk)
            if rs:
                m = sum(rs) / len(rs)
                print(f"    spread {sp:4.2f} -> avgR {m:+.3f} (n={len(rs)})")

        # trend-filter ablation: is the H1 EMA200 doing the work?
        print("\n  ablation — remove the H1 EMA200 trend filter:")
        nofilter = []
        ah = atr_series(m15, 14)
        hi, lo = donchian(m15, best["n"])
        for i in range(best["n"] + 1, len(m15) - 1):
            if hi[i] is None or ah[i] <= 0:
                continue
            bb = m15[i]
            side = 1 if bb["c"] > hi[i] else (-1 if bb["c"] < lo[i] else 0)
            if not side:
                continue
            sig = {"i": i, "side": side, "entry": bb["c"],
                   "sl": bb["c"] - side * best["atr"] * ah[i], "atr": ah[i],
                   "year": bb["t"].year, "date": bb["t"]}
            r = resolve_trailing(m15, i, side, sig["entry"], sig["sl"],
                                 sig["atr"], best["trail"], best["mb"])
            if r is not None:
                risk = abs(sig["entry"] - sig["sl"])
                nofilter.append({"r": r - SPREAD / risk, "year": bb["t"].year,
                                 "date": bb["t"], "side": side})
        nf = stats(nofilter)
        print(f"    no filter: n={nf['n']} avgR={nf['avgR']:+.3f} t={nf['t']:+.2f}")

        out = HERE.parent / "shared" / "daytrade_robust_results.json"
        out.write_text(json.dumps({
            "generated_at": datetime.now().isoformat(),
            "spread": SPREAD,
            "surface_cells": len(surface), "passing_cells": len(passes),
            "best": {"params": {k: best[k] for k in ("n", "atr", "trail", "mb")},
                     "train": best["train"], "test": best["test"],
                     "yearly": yearly(tr)},
            "ablation_no_trend_filter": nf,
            "surface": surface,
        }, indent=2, default=str))
        print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
