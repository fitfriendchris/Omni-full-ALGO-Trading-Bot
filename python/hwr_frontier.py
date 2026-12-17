#!/usr/bin/env python3
"""
hwr_frontier.py — what high-win-rate territory is actually reachable?

hwr_search.py tested 1,632 configurations and found none meeting
(win >= 78%, positive expectancy, positive train AND test, test t >= 1.5).
That is a result, but it is not the whole picture. This records EVERY
configuration and maps the real frontier:

  * the highest win rate that still has positive expectancy
  * the expectancy at each win-rate band (50-60, 60-70, 70-80, 80+)
  * the best out-of-sample configurations by t-stat, whatever their win rate

That answers the actual question: not "can 80% exist" (it obviously can) but
"at 80% win rate, is there still money left after the spread?"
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
from hwr_search import (  # noqa: E402
    SPREAD, attach, ema_series, entries_band, entries_consec, entries_pullback, run,
)


def main():
    tfs = sys.argv[1:] or ["H1", "H4"]
    rows = []
    for tf in tfs:
        bars = RD.load_bars("XAUUSD", tf)
        atr = atr_series(bars, 14)
        closes = [b["c"] for b in bars]
        ema20, ema50, ema200 = (ema_series(closes, 20), ema_series(closes, 50),
                                ema_series(closes, 200))
        base = []
        for ema_len in (20, 50):
            for dev in (0.5, 1.0, 1.5):
                for tr_on in (True, False):
                    base.append((f"pullback e{ema_len} dev{dev} tr{int(tr_on)}",
                                 entries_pullback(bars, atr, ema20, ema50, ema200,
                                                  ema_len, dev, tr_on)))
        for n_red in (2, 3, 4):
            for tr_on in (True, False):
                base.append((f"consec_red n{n_red} tr{int(tr_on)}",
                             entries_consec(bars, atr, ema200, n_red, tr_on)))
        for kdev in (0.5, 1.0, 1.5):
            for tr_on in (True, False):
                base.append((f"band k{kdev} tr{int(tr_on)}",
                             entries_band(bars, atr, ema50, kdev, tr_on, ema200)))

        print(f"{tf}: evaluating...", flush=True)
        for fam, ents in base:
            if len(ents) < 40:
                continue
            for tp_atr, sl_atr in itertools.product((0.2, 0.25, 0.35, 0.5, 0.75, 1.0, 1.5),
                                                    (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)):
                if tp_atr / sl_atr < 0.15:
                    continue
                for max_bars in (24, 48, 96):
                    e2 = attach(ents, atr, tp_atr, sl_atr)
                    trades = run(bars, atr, e2, max_bars)
                    if len(trades) < 60:
                        continue
                    a, b = split(trades)
                    if a["n"] < 25 or b["n"] < 20:
                        continue
                    full = stats(trades)
                    rows.append({"tf": tf, "family": fam, "tp": tp_atr,
                                 "sl": sl_atr, "ratio": round(tp_atr / sl_atr, 2),
                                 "max_bars": max_bars, "full": full,
                                 "train": a, "test": b, "yearly": yearly(trades)})

    print(f"\ntotal configurations recorded: {len(rows)}")

    # ---- frontier: expectancy by win-rate band ----
    print()
    print("=" * 104)
    print("FRONTIER — is there money left at high win rates?")
    print("=" * 104)
    print(f"{'win band':14s} {'configs':>8} {'median avgR':>12} {'best avgR':>10} "
          f"{'% with avgR>0':>14}")
    bands = [(0, 40), (40, 50), (50, 60), (60, 70), (70, 80), (80, 101)]
    for lo, hi in bands:
        sub = [r for r in rows if lo <= r["full"]["win"] < hi]
        if not sub:
            print(f"{f'{lo}-{hi-1}%':14s} {0:8d} {'-':>12} {'-':>10} {'-':>14}")
            continue
        exp = sorted(r["full"]["avgR"] for r in sub)
        med = exp[len(exp) // 2]
        pos = sum(1 for r in sub if r["full"]["avgR"] > 0) / len(sub) * 100
        print(f"{f'{lo}-{hi-1}%':14s} {len(sub):8d} {med:+12.3f} "
              f"{max(exp):+10.3f} {pos:13.1f}%")

    # ---- highest win rate that still makes money out-of-sample ----
    print()
    print("=" * 104)
    print("HIGHEST WIN RATE with POSITIVE expectancy in BOTH train and test")
    print("=" * 104)
    good = [r for r in rows if r["full"]["avgR"] > 0 and r["train"]["avgR"] > 0
            and r["test"]["avgR"] > 0]
    good.sort(key=lambda r: r["full"]["win"], reverse=True)
    print(f"  {len(good)} of {len(rows)} configurations are positive in both windows")
    for r in good[:10]:
        print(f"  {r['tf']:4s} {r['family']:26s} tp{r['tp']} sl{r['sl']} "
              f"({r['ratio']}:1) maxb{r['max_bars']}")
        print(f"       win {r['full']['win']}%  avgR {r['full']['avgR']:+.3f}  "
              f"PF {r['full']['pf']}  n={r['full']['n']}  "
              f"train {r['train']['avgR']:+.3f}  test {r['test']['avgR']:+.3f} "
              f"(t {r['test']['t']:+.2f})")
        print(f"       yearly {r['yearly']}")

    # ---- best out-of-sample overall ----
    print()
    print("=" * 104)
    print("BEST OUT-OF-SAMPLE (highest test t-stat)")
    print("=" * 104)
    top = sorted(rows, key=lambda r: r["test"]["t"], reverse=True)[:10]
    for r in top:
        print(f"  {r['tf']:4s} {r['family']:26s} tp{r['tp']} sl{r['sl']} "
              f"({r['ratio']}:1) maxb{r['max_bars']}")
        print(f"       win {r['full']['win']}%  avgR {r['full']['avgR']:+.3f}  "
              f"PF {r['full']['pf']}  train {r['train']['avgR']:+.3f}  "
              f"test {r['test']['avgR']:+.3f} t {r['test']['t']:+.2f} "
              f"n={r['test']['n']}")
        print(f"       yearly {r['yearly']}")

    out = HERE.parent / "shared" / "hwr_frontier.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "spread": SPREAD, "rows": rows},
                              indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
