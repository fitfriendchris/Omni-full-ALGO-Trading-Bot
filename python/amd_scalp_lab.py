#!/usr/bin/env python3
"""
amd_scalp_lab.py — test the AMD model (Accumulation -> Manipulation -> Distribution)
targeting opposing liquidity, across EVERY timeframe this feed has history for.

THE HYPOTHESIS (stated precisely enough to be falsified)
  1. ACCUMULATION — price builds a range (session range, or a compressed rolling
     range). Liquidity collects above the high and below the low.
  2. MANIPULATION — price wicks BEYOND one boundary by a meaningful penetration,
     then closes back INSIDE the range. That is the stop-run / liquidity grab.
  3. DISTRIBUTION — the real move goes the other way, to take the OPPOSING
     liquidity (the far boundary of the accumulation range).

So the trade is: after a failed breakout, enter against the sweep, target the
opposite side of the range.

WHY THIS IS NOT THE SAME AS THE EARLIER FAILED SWEEP TEST
The earlier test swept ANY previous-day high/low and aimed at a fixed R multiple.
This one requires the accumulation precondition (a real range to sweep) and takes
the opposing liquidity as the target. Those two changes are the whole idea, so
they get tested explicitly — including ablations that remove each one.

DISCIPLINE (identical to the rest of this research)
  * entry at the close of the manipulation bar
  * STOP WINS TIES when a bar contains both stop and target
  * live spread 0.58 charged on every trade
  * one position at a time
  * train (<= 2024-12-31) / test (>= 2025-01-01); parameters chosen on train

DATA HONESTY
  M15 100,000 bars (2022-09 -> 2026-12)   <- finest usable scalp granularity
  H1   30,000 bars (2021-11 -> 2026-12)
  H4   15,000 bars (2017-03 -> 2026-12)
  D1    2,000 bars (2019-03 -> 2026-12)
  M1 (800 bars) and M5 (400 bars) are ~1 day of history — no backtest possible.
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import datetime, date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mt5_connector  # noqa: E402
import pdhl_edge as P  # noqa: E402

SPREAD = 0.58
TRAIN_END = date(2024, 12, 31)


# --------------------------------------------------------------- indicators
def atr_at(bars, i, n=14):
    trs = []
    for j in range(max(1, i - n + 1), i + 1):
        pc = bars[j - 1]["c"]
        trs.append(max(bars[j]["h"] - bars[j]["l"],
                       abs(bars[j]["h"] - pc), abs(bars[j]["l"] - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def atr_series(bars, n=14):
    return [atr_at(bars, i, n) for i in range(len(bars))]


# --------------------------------------------------------------- ranges
def ranges_session(bars, start_h=0, end_h=7):
    """One accumulation range per day, built from the hours in [start_h, end_h)."""
    by_day = defaultdict(list)
    for i, b in enumerate(bars):
        by_day[b["t"].date()].append(i)
    out = []
    for d, idxs in sorted(by_day.items()):
        win = [i for i in idxs if start_h <= bars[i]["t"].hour < end_h]
        after = [i for i in idxs if bars[i]["t"].hour >= end_h]
        if len(win) < 4 or not after:
            continue
        hi = max(bars[i]["h"] for i in win)
        lo = min(bars[i]["l"] for i in win)
        if hi <= lo:
            continue
        out.append({"hi": hi, "lo": lo, "end_i": max(win), "start_i": min(win),
                    "scan_from": min(after), "scan_to": max(after),
                    "day": d, "kind": "session"})
    return out


def ranges_rolling(bars, lookback, compression_k, atr):
    """A range qualifies only when its width is compressed vs recent volatility."""
    out = []
    for i in range(lookback, len(bars) - 1):
        w = bars[i - lookback:i]
        hi = max(b["h"] for b in w)
        lo = min(b["l"] for b in w)
        width = hi - lo
        if width <= 0 or atr[i] <= 0:
            continue
        # accumulation = narrower than compression_k x ATR per bar equivalent
        if width > compression_k * atr[i] * math.sqrt(lookback):
            continue
        out.append({"hi": hi, "lo": lo, "end_i": i - 1, "start_i": i - lookback,
                    "scan_from": i, "scan_to": min(i + lookback, len(bars) - 1),
                    "day": bars[i]["t"].date(), "kind": "rolling"})
    return out


# --------------------------------------------------------------- detection
def find_manipulation(bars, atr, rng, min_pen=0.10, max_pen=1.50, one_shot=True):
    """First bar after accumulation that wicks outside then closes back inside."""
    hi, lo = rng["hi"], rng["lo"]
    width = hi - lo
    for i in range(rng["scan_from"], rng["scan_to"] + 1):
        if i >= len(bars) - 1:
            break
        b = bars[i]
        a = atr[i]
        if a <= 0:
            continue
        up_pen = b["h"] - hi
        dn_pen = lo - b["l"]
        # sweep of the HIGH, closes back inside -> expect distribution DOWN
        if up_pen > 0 and b["c"] < hi:
            if min_pen * width <= up_pen <= max_pen * width:
                return {"i": i, "side": -1, "entry": b["c"], "extreme": b["h"],
                        "target": lo, "range_hi": hi, "range_lo": lo,
                        "pen": up_pen, "width": width, "date": b["t"]}
        # sweep of the LOW, closes back inside -> expect distribution UP
        if dn_pen > 0 and b["c"] > lo:
            if min_pen * width <= dn_pen <= max_pen * width:
                return {"i": i, "side": 1, "entry": b["c"], "extreme": b["l"],
                        "target": hi, "range_hi": hi, "range_lo": lo,
                        "pen": dn_pen, "width": width, "date": b["t"]}
        if one_shot:
            continue
    return None


# --------------------------------------------------------------- execution
def resolve(bars, i, side, entry, sl, tp, max_bars):
    """Stop wins ties. Returns (R before costs, bars held) or None."""
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    for k in range(1, max_bars + 1):
        j = i + k
        if j >= len(bars):
            return (bars[-1]["c"] - entry) * side / risk, k
        b = bars[j]
        hit_sl = (b["l"] <= sl) if side > 0 else (b["h"] >= sl)
        hit_tp = (b["h"] >= tp) if side > 0 else (b["l"] <= tp)
        if hit_sl:
            return -1.0, k
        if hit_tp:
            return (tp - entry) * side / risk, k
    j = min(i + max_bars, len(bars) - 1)
    return (bars[j]["c"] - entry) * side / risk, max_bars


def run_amd(bars, atr, ranges, max_bars, sl_buf_atr=0.5, sl_buf_range=0.10,
            target_mode="opposing", fixed_r=2.0, dedupe=True):
    results = []
    busy = -1
    for rng in ranges:
        d = find_manipulation(bars, atr, rng)
        if not d:
            continue
        i, side = d["i"], d["side"]
        if dedupe and i <= busy:
            continue
        entry = d["entry"]
        buf = max(sl_buf_atr * atr[i], sl_buf_range * d["width"])
        # long (bought after a low sweep): stop below the sweep low
        # short (sold after a high sweep): stop above the sweep high
        if side > 0:
            sl = d["extreme"] - buf
        else:
            sl = d["extreme"] + buf
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        if target_mode == "opposing":
            tp = d["target"]
        elif target_mode == "fixed":
            tp = entry + side * fixed_r * risk
        elif target_mode == "beyond":
            tp = d["extreme"] + side * fixed_r * risk
        else:
            tp = d["target"]
        out = resolve(bars, i, side, entry, sl, tp, max_bars)
        if out is None:
            continue
        r, held = out
        r_net = r - SPREAD / risk
        results.append({"r": r_net, "date": d["date"], "side": side,
                        "year": d["date"].year, "held": held})
        busy = i + held          # no overlapping positions
    return results


def stats(ts):
    if not ts:
        return {"n": 0, "avgR": 0.0, "t": 0.0, "win": 0.0, "pf": 0.0, "totalR": 0.0}
    rs = [t["r"] for t in ts]
    n = len(rs)
    m = sum(rs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in rs) / (n - 1)) if n > 1 else 0.0
    t = m / (sd / math.sqrt(n)) if sd > 0 else 0.0
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x < 0)
    return {"n": n, "avgR": round(m, 4), "t": round(t, 2),
            "win": round(sum(1 for x in rs if x > 0) / n * 100, 1),
            "pf": round(gp / gl, 2) if gl > 0 else 99.0,
            "totalR": round(sum(rs), 1)}


def split(ts):
    tr = [t for t in ts if t["date"].date() <= TRAIN_END]
    te = [t for t in ts if t["date"].date() > TRAIN_END]
    return stats(tr), stats(te)


def yearly(ts):
    y = defaultdict(list)
    for t in ts:
        y[t["year"]].append(t["r"])
    return {k: round(sum(v), 1) for k, v in sorted(y.items())}


# --------------------------------------------------------------- main matrix
def main():
    print("loading bars...", flush=True)
    data = {}
    for tf in ("M15", "H1", "H4", "D1"):
        b = P.norm(mt5_connector.get_bars("XAUUSD", tf, 100000 if tf == "M15" else 30000))
        data[tf] = b
        print(f"  {tf}: {len(b)} bars {b[0]['t']} -> {b[-1]['t']}")

    TF_CFG = {
        "M15": {"max_bars": [4, 8, 16, 32], "roll": [32, 64]},
        "H1":  {"max_bars": [2, 4, 8, 12], "roll": [12, 24]},
        "H4":  {"max_bars": [1, 2, 4, 8], "roll": [6, 12]},
        "D1":  {"max_bars": [1, 2, 3, 5], "roll": [3, 5]},
    }

    rows = []
    for tf, cfg in TF_CFG.items():
        bars = data[tf]
        atr = atr_series(bars, 14)
        print()
        print("=" * 108)
        print(f"TIMEFRAME {tf}  ({len(bars)} bars)")
        print("=" * 108)
        print(f"{'variant':38s} {'hold':>5} {'trN':>5} {'trR':>7} {'trt':>6} "
              f"{'teN':>5} {'teR':>7} {'tet':>6} {'tePF':>5}  verdict")

        # --- A: session accumulation (only meaningful intraday) ---
        if tf in ("M15", "H1"):
            rsess = ranges_session(bars, 0, 7)
            for mb in cfg["max_bars"]:
                ts = run_amd(bars, atr, rsess, mb)
                a, b = split(ts)
                v = "PASS" if (a["n"] > 30 and b["n"] > 30 and
                               a["avgR"] > 0 and b["avgR"] > 0) else "fail"
                rows.append({"tf": tf, "variant": "A: session accumulation", "hold": mb,
                             "train": a, "test": b, "verdict": v,
                             "yearly": yearly(ts)})
                print(f"{'A: session accumulation':38s} {mb:5d} {a['n']:5d} "
                      f"{a['avgR']:+7.3f} {a['t']:+6.2f} {b['n']:5d} "
                      f"{b['avgR']:+7.3f} {b['t']:+6.2f} {b['pf']:5.2f}  {v}")

        # --- B: rolling compressed accumulation ---
        for lb in cfg["roll"]:
            rroll = ranges_rolling(bars, lb, 1.0, atr)
            for mb in (cfg["max_bars"][1:3]):
                ts = run_amd(bars, atr, rroll, mb)
                a, b = split(ts)
                v = "PASS" if (a["n"] > 30 and b["n"] > 30 and
                               a["avgR"] > 0 and b["avgR"] > 0) else "fail"
                rows.append({"tf": tf, "variant": f"B: rolling compression lb={lb}",
                             "hold": mb, "train": a, "test": b, "verdict": v,
                             "yearly": yearly(ts)})
                print(f"{f'B: rolling compression lb={lb}':38s} {mb:5d} {a['n']:5d} "
                      f"{a['avgR']:+7.3f} {a['t']:+6.2f} {b['n']:5d} "
                      f"{b['avgR']:+7.3f} {b['t']:+6.2f} {b['pf']:5.2f}  {v}")

        # --- C: ablation, no accumulation requirement (any sweep of a 20-bar range) ---
        rnone = [{"hi": max(x["h"] for x in bars[max(0, i - 20):i]),
                  "lo": min(x["l"] for x in bars[max(0, i - 20):i]),
                  "end_i": i - 1, "start_i": max(0, i - 20),
                  "scan_from": i, "scan_to": min(i + 20, len(bars) - 1),
                  "day": bars[i]["t"].date(), "kind": "none"}
                 for i in range(21, len(bars) - 1)]
        mb = cfg["max_bars"][1]
        ts = run_amd(bars, atr, rnone, mb)
        a, b = split(ts)
        v = "PASS" if (a["n"] > 30 and b["n"] > 30 and
                       a["avgR"] > 0 and b["avgR"] > 0) else "fail"
        rows.append({"tf": tf, "variant": "C: ablation no accumulation filter",
                     "hold": mb, "train": a, "test": b, "verdict": v,
                     "yearly": yearly(ts)})
        print(f"{'C: ablation no accumulation filter':38s} {mb:5d} {a['n']:5d} "
              f"{a['avgR']:+7.3f} {a['t']:+6.2f} {b['n']:5d} "
              f"{b['avgR']:+7.3f} {b['t']:+6.2f} {b['pf']:5.2f}  {v}")

        # --- D: target fixed R instead of opposing liquidity ---
        rsess = ranges_session(bars, 0, 7) if tf in ("M15", "H1") else \
            ranges_rolling(bars, cfg["roll"][0], 1.0, atr)
        mb = cfg["max_bars"][2]
        ts = run_amd(bars, atr, rsess, mb, target_mode="fixed", fixed_r=2.0)
        a, b = split(ts)
        v = "PASS" if (a["n"] > 30 and b["n"] > 30 and
                       a["avgR"] > 0 and b["avgR"] > 0) else "fail"
        rows.append({"tf": tf, "variant": "D: fixed 2R target", "hold": mb,
                     "train": a, "test": b, "verdict": v, "yearly": yearly(ts)})
        print(f"{'D: fixed 2R target':38s} {mb:5d} {a['n']:5d} "
              f"{a['avgR']:+7.3f} {a['t']:+6.2f} {b['n']:5d} "
              f"{b['avgR']:+7.3f} {b['t']:+6.2f} {b['pf']:5.2f}  {v}")

    out = HERE.parent / "shared" / "amd_scalp_results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "spread": SPREAD, "rows": rows},
                              indent=2, default=str))
    passes = [r for r in rows if r["verdict"] == "PASS"]
    print()
    print("=" * 108)
    print(f"RESULT: {len(passes)} of {len(rows)} configurations pass both windows")
    print("=" * 108)
    for r in passes:
        print(f"  {r['tf']:4s} {r['variant']:38s} hold={r['hold']:3d} "
              f"train {r['train']['avgR']:+.3f} (t{r['train']['t']:+.2f}) "
              f"test {r['test']['avgR']:+.3f} (t{r['test']['t']:+.2f})")
        print(f"       yearly {r['yearly']}")
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
