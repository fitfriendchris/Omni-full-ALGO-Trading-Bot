#!/usr/bin/env python3
"""
amd_ablation.py — which of the specified conditions help, and which hurt?

The full sequence (accumulation -> 25-500 pip breakout -> 25-50 pip manipulation
-> deceleration -> distribution to opposing liquidity, RR>=2) produced 0 of 8
passing variants on gold. This removes one condition at a time to find out
whether a subset works, and to tell you precisely which rules are costing money.

Ablations on M15 and H1 (H1/H4 have too few setups to conclude anything):
  full           all four gates on  (your exact spec)
  no slowdown    drop the deceleration requirement
  no man gate    drop the 25-50 pip manipulation size filter
  no bo gate     drop the 25-500 pip breakout size filter
  no RR gate     take every sequence regardless of reward-risk
  only RR>=2     drop the two size gates, keep only RR>=2
  only sizes     keep both size gates, drop RR
  none           no gates at all (raw sequence)
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, split, yearly  # noqa: E402
from amd_v3 import CFG, execute, find_setups  # noqa: E402

VARIANTS = {
    "full spec":            {},
    "no slowdown req":      {"use_slow": False},
    "no manipulation gate": {"use_man_gate": False},
    "no breakout gate":     {"use_bo_gate": False},
    "no RR gate":           {"use_rr_gate": False},
    "only RR>=2":           {"use_slow": False, "use_man_gate": False,
                             "use_bo_gate": False},
    "only size gates":      {"use_rr_gate": False},
    "no gates at all":      {"use_slow": False, "use_man_gate": False,
                             "use_bo_gate": False, "use_rr_gate": False},
}


def main():
    data = {tf: RD.load_bars("XAUUSD", tf) for tf in ("M15", "H1")}
    rows = []
    for tf, bars in data.items():
        atr = atr_series(bars, 14)
        print()
        print("=" * 106)
        print(f"ABLATION — {tf}   ({len(bars)} bars)")
        print("=" * 106)
        print(f"{'variant':22s} {'trN':>5} {'trR':>7} {'trWin':>6} {'trt':>6} "
              f"{'teN':>5} {'teR':>7} {'teWin':>6} {'tet':>6} {'tePF':>5}  verdict")
        for name, over in VARIANTS.items():
            cfg = copy.deepcopy(CFG)
            cfg.update(over)
            setups = find_setups(bars, atr, cfg)
            tr = execute(bars, setups)
            a, b = split(tr)
            if a["n"] < 20 or b["n"] < 10:
                print(f"{name:22s} {a['n']:5d} {a['avgR']:+7.3f} {'':6} "
                      f"{'':6} {b['n']:5d} {b['avgR']:+7.3f} {'':6} {'':6} "
                      f"{'':5}  too few")
                continue
            ok = a["avgR"] > 0 and b["avgR"] > 0
            rows.append({"tf": tf, "variant": name, "train": a, "test": b,
                         "verdict": "PASS" if ok else "fail",
                         "yearly": yearly(tr)})
            print(f"{name:22s} {a['n']:5d} {a['avgR']:+7.3f} {a['win']:6.1f} "
                  f"{a['t']:+6.2f} {b['n']:5d} {b['avgR']:+7.3f} {b['win']:6.1f} "
                  f"{b['t']:+6.2f} {b['pf']:5.2f}  {'PASS' if ok else 'fail'}")

    print()
    print("=" * 106)
    print("WHAT THE ABLATION SAYS")
    print("=" * 106)
    for tf in ("M15", "H1"):
        sub = [r for r in rows if r["tf"] == tf]
        if not sub:
            continue
        best = max(sub, key=lambda r: r["test"]["avgR"])
        print(f"  {tf}: best out-of-sample variant = '{best['variant']}' "
              f"train {best['train']['avgR']:+.3f} / test {best['test']['avgR']:+.3f} "
              f"(t {best['test']['t']:+.2f})")
    passes = [r for r in rows if r["verdict"] == "PASS"]
    print(f"\n  variants passing both windows: {len(passes)} of {len(rows)}")

    out = HERE.parent / "shared" / "amd_ablation.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "rows": rows}, indent=2, default=str))
    print(f"  written {out}")


if __name__ == "__main__":
    main()
