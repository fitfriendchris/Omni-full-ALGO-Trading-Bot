#!/usr/bin/env python3
"""
gold_daytrade_final.py — select on TRAIN, validate on TEST, then stress.

The parameter surface in gold_daytrade_robust.py was selected by TEST avgR in
one report line, which is itself a way to overfit. This script fixes that
protocol:

  SELECT the parameter set by highest TRAIN t-statistic (2022-09 .. 2024-12).
  VALIDATE it on TEST (2025-01 .. 2026-12) which was never used to choose.
  Then stress it: long-only vs both sides, rolling 6-month consistency,
  spread sensitivity, and a per-year breakdown.

Rules under test (the mechanical shape that survived the surface sweep):
  H1 EMA200 trend filter -> M15 55-bar channel breakout in trend direction ->
  2.5x ATR(14) initial stop -> 3.0x ATR trailing stop -> 96-bar (24h) time cap.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mt5_connector  # noqa: E402
import pdhl_edge as P  # noqa: E402
from gold_daytrade_lab import SPREAD, TRAIN, TEST, stats, yearly  # noqa: E402
from gold_daytrade_robust import build, execute  # noqa: E402


def rolling(tr, months=6):
    """avgR per rolling 6-month bucket, to expose regime dependence."""
    buckets = {}
    for t in tr:
        d = t["date"].date()
        key = f"{d.year}-H{1 if d.month <= 6 else 2}"
        buckets.setdefault(key, []).append(t["r"])
    return {k: (round(sum(v) / len(v), 3), len(v)) for k, v in sorted(buckets.items())}


def main():
    print("loading...", flush=True)
    m15 = P.norm(mt5_connector.get_bars("XAUUSD", "M15", 100000))
    h1 = P.norm(mt5_connector.get_bars("XAUUSD", "H1", 30000))

    # ---- selection on TRAIN only: highest train t ----
    best = None
    for n in [40, 55, 80, 110]:
        for am in [2.0, 2.5, 3.0, 4.0]:
            for tm in [2.0, 3.0]:
                for mb in [48, 96]:
                    sigs = build(m15, h1, n, am, tm, mb)
                    tr = execute(sigs, m15, tm, mb)
                    a = stats([t for t in tr if TRAIN[0] <= t["date"].date() <= TRAIN[1]])
                    if a.get("n", 0) < 100:
                        continue
                    if best is None or a["t"] > best[0]["t"]:
                        best = (a, {"n": n, "atr": am, "trail": tm, "mb": mb})
    a, params = best
    print(f"\nSELECTED ON TRAIN ONLY (highest train t): {params}")
    print(f"  train: n={a['n']} avgR={a['avgR']:+.3f} t={a['t']:+.2f} PF={a['pf']}")

    sigs = build(m15, h1, params["n"], params["atr"], params["trail"], params["mb"])
    tr = execute(sigs, m15, params["trail"], params["mb"])
    trn = [t for t in tr if TRAIN[0] <= t["date"].date() <= TRAIN[1]]
    tst = [t for t in tr if TEST[0] <= t["date"].date() <= TEST[1]]
    A, B = stats(trn), stats(tst)
    print(f"\nVALIDATION (unseen): n={B['n']} win={B['win']}% avgR={B['avgR']:+.3f} "
          f"t={B['t']:+.2f} PF={B['pf']}")
    print(f"  totalR test {B['totalR']} | totalR train {A['totalR']}")
    verdict = "VALIDATED" if (A["avgR"] > 0 and B["avgR"] > 0 and B["t"] > 1.0) \
        else "WEAK/FAIL"
    print(f"  -> {verdict}")

    print(f"\nyearly: {yearly(tr)}")
    print(f"rolling 6-month (avgR, n): {rolling(tr)}")

    # ---- long only vs both ----
    longs = [t for t in tr if t["side"] > 0]
    L = stats(longs)
    Ltr = stats([t for t in longs if TRAIN[0] <= t["date"].date() <= TRAIN[1]])
    Lte = stats([t for t in longs if TEST[0] <= t["date"].date() <= TEST[1]])
    print(f"\nLONG ONLY: n={L['n']} avgR={L['avgR']:+.3f} t={L['t']:+.2f} PF={L['pf']}")
    print(f"  train n={Ltr.get('n')} avgR={Ltr.get('avgR')} t={Ltr.get('t')}")
    print(f"  test  n={Lte.get('n')} avgR={Lte.get('avgR')} t={Lte.get('t')}")
    print(f"  yearly: {yearly(longs)}  rolling: {rolling(longs)}")
    S = stats([t for t in tr if t["side"] < 0])
    print(f"SHORT ONLY: n={S['n']} avgR={S['avgR']:+.3f} t={S['t']:+.2f}")

    # ---- spread sensitivity on the deduped trade list ----
    print("\nspread sensitivity (long-only trades):")
    base_rs = []
    for s in sigs:
        if s["side"] <= 0:
            continue
    # recompute R-before-spread per long trade
    for s in sigs:
        if s["side"] <= 0:
            continue
        from gold_daytrade_robust import resolve_trailing
        r = resolve_trailing(m15, s["i"], s["side"], s["entry"], s["sl"], s["atr"],
                             params["trail"], params["mb"])
        risk = abs(s["entry"] - s["sl"])
        if r is not None and risk > 0:
            base_rs.append((r, risk))
    for sp in [0.0, 0.53, 1.0, 1.5]:
        vals = [r - sp / risk for r, risk in base_rs]
        if vals:
            m = sum(vals) / len(vals)
            print(f"  spread {sp:4.2f} -> avgR {m:+.3f} (n={len(vals)})")

    out = HERE.parent / "shared" / "daytrade_final_results.json"
    out.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(),
        "protocol": "select on train t-stat, validate on unseen test",
        "selected_params": params,
        "train": A, "test": B, "verdict": verdict,
        "yearly": yearly(tr), "rolling_6m": rolling(tr),
        "long_only": {"all": L, "train": Ltr, "test": Lte,
                      "yearly": yearly(longs)},
        "short_only": S,
        "spread": SPREAD,
    }, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
