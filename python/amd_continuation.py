#!/usr/bin/env python3
"""
amd_continuation.py — the mirror test.

amd_scalp_lab.py showed the AMD reversal trade (enter against the manipulation
sweep, target opposing liquidity) loses on every timeframe and every variant:
M15 -0.200R, H1 -0.182R, H4 -0.028R, PF 0.60-0.79 in all cases. Uniformly
negative results that stable are information: it suggests the sweep CONTINUES
more often than it reverses.

If a reversal strategy loses ~0.20R at PF 0.70, the mirror is not simply +0.20R,
because the stop and target geometry differ. So it has to be measured, not
assumed. This script trades the identical detection trigger but goes WITH the
sweep:

    high sweep, close back inside -> go LONG  (expect the high to be taken again)
    low sweep,  close back inside -> go SHORT (expect the low to be taken again)
    stop: the opposite boundary of the accumulation range
    target: the sweep extreme plus 1.0x the range width beyond it

Same discipline: entry at close, stop wins ties, 0.58 spread, no overlapping
positions, train/test split at 2024-12-31.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mt5_connector  # noqa: E402
import pdhl_edge as P  # noqa: E402
from amd_scalp_lab import (  # noqa: E402
    SPREAD, atr_series, find_manipulation, ranges_session, ranges_rolling,
    resolve, split, stats, yearly,
)


def run_continuation(bars, atr, ranges, max_bars, width_mult=1.0,
                     sl_buf_atr=0.5, dedupe=True):
    out = []
    busy = -1
    for rng in ranges:
        d = find_manipulation(bars, atr, rng)
        if not d:
            continue
        i = d["i"]
        if dedupe and i <= busy:
            continue
        sweep_side = d["side"]        # -1 = swept the high
        side = -sweep_side            # CONTINUATION: trade with the sweep
        entry = d["entry"]
        width = d["width"]
        buf = max(sl_buf_atr * atr[i], 0.10 * width)
        if side > 0:
            # long after a high sweep: stop below the range low
            sl = d["range_lo"] - buf
            tp = d["extreme"] + width_mult * width      # next liquidity above
        else:
            sl = d["range_hi"] + buf
            tp = d["extreme"] - width_mult * width
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        res = resolve(bars, i, side, entry, sl, tp, max_bars)
        if res is None:
            continue
        r, held = res
        out.append({"r": r - SPREAD / risk, "date": d["date"], "side": side,
                    "year": d["date"].year, "held": held})
        busy = i + held
    return out


def main():
    print("loading...", flush=True)
    data = {tf: P.norm(mt5_connector.get_bars("XAUUSD", tf, 100000 if tf == "M15" else 30000))
            for tf in ("M15", "H1", "H4", "D1")}
    cfg = {"M15": ([4, 8, 16, 32], 64), "H1": ([2, 4, 8, 12], 24),
           "H4": ([1, 2, 4, 8], 12), "D1": ([1, 2, 3, 5], 5)}

    rows = []
    for tf, bars in data.items():
        atr = atr_series(bars, 14)
        holds, roll_lb = cfg[tf]
        print()
        print("=" * 104)
        print(f"CONTINUATION (trade WITH the sweep) — {tf}  {len(bars)} bars")
        print("=" * 104)
        print(f"{'variant':34s} {'hold':>4} {'trN':>5} {'trR':>7} {'trt':>6} "
              f"{'teN':>5} {'teR':>7} {'tet':>6} {'tePF':>5}  verdict")

        variants = []
        if tf in ("M15", "H1"):
            variants.append(("session accumulation", ranges_session(bars, 0, 7)))
        variants.append((f"rolling compression lb={roll_lb}",
                         ranges_rolling(bars, roll_lb, 1.0, atr)))

        for name, ranges in variants:
            for mb in holds[1:3]:
                ts = run_continuation(bars, atr, ranges, mb)
                a, b = split(ts)
                ok = (a["n"] > 30 and b["n"] > 30 and a["avgR"] > 0 and b["avgR"] > 0)
                v = "PASS" if ok else "fail"
                rows.append({"tf": tf, "variant": name, "hold": mb,
                             "train": a, "test": b, "verdict": v,
                             "yearly": yearly(ts)})
                print(f"{name:34s} {mb:4d} {a['n']:5d} {a['avgR']:+7.3f} "
                      f"{a['t']:+6.2f} {b['n']:5d} {b['avgR']:+7.3f} "
                      f"{b['t']:+6.2f} {b['pf']:5.2f}  {v}")

    passes = [r for r in rows if r["verdict"] == "PASS"]
    print()
    print("=" * 104)
    print(f"RESULT: {len(passes)} of {len(rows)} continuation configurations pass")
    print("=" * 104)
    for r in passes:
        print(f"  {r['tf']:4s} {r['variant']:34s} hold={r['hold']:3d} "
              f"train {r['train']['avgR']:+.3f} (t{r['train']['t']:+.2f}) "
              f"test {r['test']['avgR']:+.3f} (t{r['test']['t']:+.2f}) "
              f"PF {r['test']['pf']}")
        print(f"       yearly {r['yearly']}")

    out = HERE.parent / "shared" / "amd_continuation_results.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "spread": SPREAD, "rows": rows}, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
