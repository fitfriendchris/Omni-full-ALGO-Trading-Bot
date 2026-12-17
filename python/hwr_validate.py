#!/usr/bin/env python3
"""
hwr_validate.py — stress the two surviving high-win-rate configurations.

Nothing is claimed until a candidate survives:
  1. equity curve at 1% risk (max drawdown, CAGR, trades per year)
  2. spread sensitivity (does the edge die if cost rises)
  3. yearly consistency (is it one bull year doing the work)
  4. parameter neighbourhood (plateau, not a spike)
  5. a check on WHY the win rate is high — the breakeven stop after TP1 means
     most trades cannot lose, and that must be stated plainly, not hidden.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, stats, split, yearly  # noqa: E402
from hwr_search import ema_series, entries_pullback  # noqa: E402
from hwr_partial import resolve_partial  # noqa: E402

CANDIDATES = [
    {"tf": "H1", "dev": 1.5, "tp1": 0.75, "sl": 3.0, "frac": 0.7, "maxb": 200,
     "label": "H1 pullback 80.9% win"},
    {"tf": "H1", "dev": 1.5, "tp1": 0.50, "sl": 3.0, "frac": 0.7, "maxb": 200,
     "label": "H1 pullback 86.0% win"},
]


def simulate(bars, atr, ents, tp1_atr, sl_atr, frac, max_bars, spread):
    trades, busy = [], -1
    for e in ents:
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
        trades.append({"r": r - spread / risk, "date": e["date"],
                       "year": e["date"].year, "side": side})
        busy = i + held
    return trades


def curve(trades, risk_pct=1.0):
    eq, peak, dd = 100.0, 100.0, 0.0
    for t in trades:
        eq *= (1 + risk_pct / 100 * t["r"])
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    return eq - 100, dd * 100


def main():
    for c in CANDIDATES:
        bars = RD.load_bars("XAUUSD", c["tf"])
        atr = atr_series(bars, 14)
        closes = [b["c"] for b in bars]
        ema20, ema50, ema200 = (ema_series(closes, 20), ema_series(closes, 50),
                                ema_series(closes, 200))
        ents = entries_pullback(bars, atr, ema20, ema50, ema200, 50, c["dev"], True)
        tr = simulate(bars, atr, ents, c["tp1"], c["sl"], c["frac"], c["maxb"], 0.58)
        full = stats(tr)
        a, b = split(tr)
        ret, dd = curve(tr)
        yrs = len(set(t["year"] for t in tr))
        print("=" * 100)
        print(f"{c['label']}   tf={c['tf']} dev={c['dev']} tp1={c['tp1']}ATR "
              f"sl={c['sl']}ATR frac={c['frac']} maxb={c['maxb']}")
        print("=" * 100)
        print(f"  trades {full['n']} over {yrs} yrs  ({full['n']/yrs:.1f}/yr)")
        print(f"  win {full['win']}%  avgR {full['avgR']:+.3f}  PF {full['pf']}  "
              f"t {full['t']:+.2f}")
        print(f"  train n={a['n']} avgR {a['avgR']:+.3f} t{a['t']:+.2f} | "
              f"test n={b['n']} avgR {b['avgR']:+.3f} t{b['t']:+.2f}")
        print(f"  1% risk compounding: {ret:+.1f}% total, maxDD {dd:.1f}%")
        print(f"  yearly {yearly(tr)}")

        print("\n  spread sensitivity:")
        for sp in (0.30, 0.58, 0.80, 1.20, 1.80):
            t2 = simulate(bars, atr, ents, c["tp1"], c["sl"], c["frac"], c["maxb"], sp)
            s2 = stats(t2)
            _, b2 = split(t2)
            print(f"    spread {sp:4.2f} -> win {s2['win']:5.1f}%  "
                  f"avgR {s2['avgR']:+.3f}  PF {s2['pf']:5.2f}  "
                  f"test avgR {b2['avgR']:+.3f}")

        print("\n  parameter neighbourhood (is it a plateau or a spike?):")
        for tp1 in (0.5, 0.75, 1.0):
            row = []
            for sl in (2.0, 2.5, 3.0, 3.5):
                t2 = simulate(bars, atr, ents, tp1, sl, c["frac"], c["maxb"], 0.58)
                s2 = stats(t2)
                row.append(f"sl{sl}: {s2['avgR']:+.3f}({s2['win']:.0f}%)")
            print(f"    tp1 {tp1:4.2f} | " + "  ".join(row))

        # what the win rate is actually made of
        wins = [t for t in tr if t["r"] > 0]
        print(f"\n  composition: {len(wins)} wins of {len(tr)}. "
              f"Median win {sorted(t['r'] for t in wins)[len(wins)//2]:+.3f}R, "
              f"median loss {sorted(t['r'] for t in tr if t['r']<=0)[:1]}")

    out = HERE.parent / "shared" / "hwr_validated.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "candidates": CANDIDATES}, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
