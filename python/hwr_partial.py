#!/usr/bin/env python3
"""
hwr_partial.py — can a high win rate be had WITHOUT collapsing expectancy?

THE PROBLEM FOUND IN hwr_frontier.py
Across 5,121 configurations the median expectancy got WORSE as win rate rose:
    win 50-59%  median avgR -0.125
    win 60-69%  median avgR -0.090
    win 70-79%  median avgR -0.070
    win 80%+    median avgR -0.044   and only 1.8% of those configs were even positive
An 80% win rate was reachable (exactly 80.0% in one H4 pullback config) but it paid
+0.049R over ~9 trades a year — economically pointless.

THE FIX TESTED HERE: SCALE OUT
Instead of choosing between "tight target, high win rate" and "wide target, good
expectancy", take most of the position off at the tight target and let the rest
run behind the original stop. A trade counts as a WIN if the blended result is
positive. This is how professional trend traders reconcile a high hit rate with
real expectancy.

Model per trade:
  * close fraction f at TP1 (near target)        -> banked
  * move the stop on the remainder to breakeven
  * hold the remainder to max_bars
  * blended R = f*(tp1 gain) + (1-f)*(remainder) - spread/risk
"""
from __future__ import annotations

import itertools
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, stats, split, yearly  # noqa: E402
from hwr_search import SPREAD, ema_series, entries_pullback  # noqa: E402


def resolve_partial(bars, i, side, entry, tp1, sl, frac, max_bars):
    """Returns (blended R before spread, held). Stop wins ties; BE after TP1."""
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    tp1_hit = False
    banked = 0.0
    stop = sl
    for k in range(1, max_bars + 1):
        j = i + k
        if j >= len(bars):
            break
        b = bars[j]
        hit_sl = (b["l"] <= stop) if side > 0 else (b["h"] >= stop)
        hit_tp = (not tp1_hit) and ((b["h"] >= tp1) if side > 0 else (b["l"] <= tp1))
        if hit_sl:
            if tp1_hit:
                # remainder was stopped at breakeven -> keep only what TP1 banked
                return banked, k
            # FULL position is open from entry, so a stop before TP1 loses the
            # whole 1R. The earlier (1-frac)*rem was wrong: it credited the
            # un-taken portion with having no exposure.
            return -1.0, k
        if hit_tp:
            banked = frac * ((tp1 - entry) * side / risk)
            tp1_hit = True
            stop = entry          # breakeven on the remainder
    j = min(i + max_bars, len(bars) - 1)
    rem = (bars[j]["c"] - entry) * side / risk
    if tp1_hit:
        return (banked + (1 - frac) * rem), max_bars
    # TP1 never hit: the FULL position exits at the time cap
    return rem, max_bars


def run(bars, atr, entries, tp1_atr, sl_atr, frac, max_bars):
    trades, busy = [], -1
    for e in entries:
        i = e["i"]
        if i <= busy:
            continue
        a = atr[i]
        if a <= 0:
            continue
        side = e["side"]
        entry = e["entry"]
        tp1 = entry + side * tp1_atr * a
        sl = entry - side * sl_atr * a
        res = resolve_partial(bars, i, side, entry, tp1, sl, frac, max_bars)
        if res is None:
            continue
        r, held = res
        risk = abs(entry - sl)
        trades.append({"r": r - SPREAD / risk, "date": e["date"],
                       "year": e["date"].year, "side": side})
        busy = i + held
    return trades


def main():
    print("SCALED-OUT HIGH-WIN-RATE TEST")
    print("=" * 116)
    best = []
    tested = 0
    for tf in ("H1", "H4"):
        bars = RD.load_bars("XAUUSD", tf)
        atr = atr_series(bars, 14)
        closes = [b["c"] for b in bars]
        ema20, ema50, ema200 = (ema_series(closes, 20), ema_series(closes, 50),
                                ema_series(closes, 200))
        print(f"\n{tf}: {len(bars)} bars  ATR {atr[-1]:.2f}")
        print(f"{'family':26s} {'tp1':>5} {'sl':>5} {'frac':>5} {'maxb':>5} "
              f"{'n':>5} {'win%':>6} {'avgR':>7} {'PF':>5} {'t':>6} | "
              f"{'trR':>6} {'teR':>7} {'tet':>6}  yrs+")
        for dev in (1.0, 1.5):
            for tr_on in (True, False):
                ents = entries_pullback(bars, atr, ema20, ema50, ema200, 50, dev, tr_on)
                if len(ents) < 40:
                    continue
                for tp1_atr, sl_atr in itertools.product((0.5, 0.75, 1.0),
                                                         (1.5, 2.0, 3.0)):
                    for frac in (0.7, 0.8, 0.9):
                        for max_bars in (48, 96, 200):
                            tested += 1
                            tr = run(bars, atr, ents, tp1_atr, sl_atr, frac, max_bars)
                            if len(tr) < 60:
                                continue
                            a, b = split(tr)
                            if a["n"] < 25 or b["n"] < 20:
                                continue
                            full = stats(tr)
                            if not (full["win"] >= 78 and full["avgR"] > 0
                                    and a["avgR"] > 0 and b["avgR"] > 0):
                                continue
                            yr = yearly(tr)
                            posy = sum(1 for v in yr.values() if v > 0)
                            row = {"tf": tf, "family": f"pullback e50 dev{dev} tr{int(tr_on)}",
                                   "tp1": tp1_atr, "sl": sl_atr, "frac": frac,
                                   "max_bars": max_bars, "full": full, "train": a,
                                   "test": b, "yearly": yr,
                                   "pos_years": f"{posy}/{len(yr)}"}
                            best.append(row)
                            print(f"{row['family']:26s} {tp1_atr:5.2f} {sl_atr:5.2f} "
                                  f"{frac:5.1f} {max_bars:5d} {full['n']:5d} "
                                  f"{full['win']:6.1f} {full['avgR']:+7.3f} "
                                  f"{full['pf']:5.2f} {full['t']:+6.2f} | "
                                  f"{a['avgR']:+6.3f} {b['avgR']:+7.3f} "
                                  f"{b['t']:+6.2f}  {row['pos_years']}")

    print()
    print("=" * 116)
    print(f"{tested} scaled-out configurations tested. "
          f"{len(best)} meet win>=78% with positive expectancy in BOTH windows.")
    print("=" * 116)
    ranked = sorted(best, key=lambda r: r["full"]["avgR"], reverse=True)
    for r in ranked[:8]:
        print(f"  {r['tf']} {r['family']} tp1={r['tp1']} sl={r['sl']} "
              f"frac={r['frac']} maxb={r['max_bars']}")
        print(f"     win {r['full']['win']}%  avgR {r['full']['avgR']:+.3f}  "
              f"PF {r['full']['pf']}  n={r['full']['n']}  years+ {r['pos_years']}")
        print(f"     train {r['train']['avgR']:+.3f}  test {r['test']['avgR']:+.3f} "
              f"(t {r['test']['t']:+.2f})")
        print(f"     yearly {r['yearly']}")

    out = HERE.parent / "shared" / "hwr_partial.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "tested": tested, "candidates": ranked},
                              indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
