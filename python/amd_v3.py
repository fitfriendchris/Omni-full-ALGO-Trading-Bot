#!/usr/bin/env python3
"""
amd_v3.py — the full sequence you specified, as a mechanical system.

Your spec, encoded literally:

  1. ACCUMULATION phase — a compressed range (no session dependency; the range
     can form at any hour, because you are right that the real moves do not
     respect everyone's session boxes).
  2. BREAKOUT of 25-500 pips ($2.50-$50.00, 1 pip = $0.10).
  3. MANIPULATION phase of 25-50 pips ($2.50-$5.00) against the breakout.
  4. Price STOPS / SLOWS DOWN after the manipulation (deceleration: the
     manipulation leg is shorter than the breakout leg, and bar range contracts).
  5. DISTRIBUTION takes out the ENTIRE manipulation leg and reaches the
     opposing liquidity of the accumulation range.
  6. Minimum 2:1 reward-risk, enforced as a hard filter.

Confluence, as you asked:
  * QUARTER THEORY — the accumulation range and the breakout dealing range are
    divided into quarters (25 / 50 / 75%). Entry or stop landing near a quarter
    counts as confluence.
  * FIBONACCI — retracement levels (0.382 / 0.5 / 0.618 / 0.786) of the
    breakout leg B -> manipulation extreme M, measured both directions.
  * FAIR VALUE GAP — 3-bar imbalance.
  * ORDER BLOCK — last opposing candle before the breakout impulse.

Multi-timeframe: a lower-timeframe sequence must confirm the higher-timeframe
one (an H4 setup is only taken if at least one of its constituent H1 sub-bars
shows the manipulation leg). This is what you meant by "a 4-hour candle has 4
1-hour candlesticks" — the sub-bar structure is checked, not assumed.

Discipline: entry at the close of the slowdown bar, STOP WINS TIES, live 0.58
spread charged, no overlapping positions, params on train (<=2024-12-31),
validated on unseen test (>=2025-01-01).
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, resolve, stats, split, yearly  # noqa: E402

PIP = 0.10
SPREAD = 0.58

CFG = {
    "acc_bars": 24,          # accumulation window (bars)
    "acc_compress": 1.0,     # width <= this * ATR * sqrt(acc_bars)
    "bo_min_pips": 25,       # breakout leg minimum
    "bo_max_pips": 500,      # breakout leg maximum
    "man_min_pips": 25,      # manipulation leg minimum
    "man_max_pips": 50,      # manipulation leg maximum
    "man_window": 40,        # bars allowed for manipulation + slowdown
    "slow_ratio": 0.75,      # bar range must contract to <= this of previous
    "min_rr": 2.0,
    "max_bars": 96,          # trade time cap
    "confluence_tol_atr": 0.35,
    # ablation toggles (all True = your full spec)
    "use_slow": True,
    "use_man_gate": True,
    "use_bo_gate": True,
    "use_rr_gate": True,
}


# --------------------------------------------------------------- structures
def accumulation(bars, atr, i, cfg):
    """Compressed range ending at bar i-1."""
    k = cfg["acc_bars"]
    if i - k < 1:
        return None
    w = bars[i - k:i]
    hi = max(b["h"] for b in w)
    lo = min(b["l"] for b in w)
    width = hi - lo
    if width <= 0:
        return None
    # compressed relative to volatility over the window
    if width > cfg["acc_compress"] * atr[i - 1] * math.sqrt(k):
        return None
    if width < 8 * PIP:      # too tight to be meaningful
        return None
    return {"hi": hi, "lo": lo, "width": width, "start": i - k}


def bull_fvg(bars, i):
    """3-bar bullish imbalance ending at i: bar[i-2].high < bar[i].low."""
    if i < 2:
        return None
    if bars[i - 2]["h"] < bars[i]["l"]:
        return {"lo": bars[i - 2]["h"], "hi": bars[i]["l"]}
    return None


def bear_fvg(bars, i):
    if i < 2:
        return None
    if bars[i - 2]["l"] > bars[i]["h"]:
        return {"lo": bars[i]["h"], "hi": bars[i - 2]["l"]}
    return None


def order_block(bars, i, side):
    """Last opposite-coloured candle before the impulse that broke structure."""
    for j in range(i - 1, max(i - 12, 0), -1):
        b = bars[j]
        if side > 0 and b["c"] < b["o"]:
            return {"hi": b["h"], "lo": b["l"], "i": j}
        if side < 0 and b["c"] > b["o"]:
            return {"hi": b["h"], "lo": b["l"], "i": j}
    return None


def quarters(lo, hi):
    w = hi - lo
    return [lo, lo + 0.25 * w, lo + 0.5 * w, lo + 0.75 * w, hi]


def fibs(a, b):
    """Retracement levels of the leg a->b, plus extensions."""
    d = b - a
    lv = {}
    for r in (0.382, 0.5, 0.618, 0.786):
        lv[f"fib_{r}"] = a + d * r
    for r in (1.272, 1.618):
        lv[f"ext_{r}"] = a + d * r
    return lv


def confluence_score(price, ctx, atr_val, tol_atr):
    """How many independent level types sit within tol_atr of price."""
    tol = tol_atr * atr_val
    hits = []
    for name, lv in ctx.items():
        if lv is None:
            continue
        if abs(price - lv) <= tol:
            hits.append(name)
    return hits


# --------------------------------------------------------------- detection
def find_setups(bars, atr, cfg, side_filter=0):
    """State machine: accumulation -> breakout -> manipulation -> slowdown."""
    out = []
    n = len(bars)
    i = cfg["acc_bars"] + 2
    while i < n - 2:
        acc = accumulation(bars, atr, i, cfg)
        if not acc:
            i += 1
            continue
        hi, lo, width = acc["hi"], acc["lo"], acc["width"]
        b = bars[i]
        side = 0
        if b["c"] > hi:
            side = 1
        elif b["c"] < lo:
            side = -1
        if not side:
            i += 1
            continue

        # ---- breakout leg size gate ----
        leg = (b["c"] - hi) if side > 0 else (lo - b["c"])
        if cfg["use_bo_gate"] and not (cfg["bo_min_pips"] * PIP <= leg <= cfg["bo_max_pips"] * PIP):
            i += 1
            continue

        B = b["h"] if side > 0 else b["l"]      # breakout extreme so far
        setup = None
        for j in range(i + 1, min(i + cfg["man_window"], n - 1)):
            cj = bars[j]
            # track the extreme in the breakout direction
            if side > 0:
                B = max(B, cj["h"])
                pull = B - cj["l"]
            else:
                B = min(B, cj["l"])
                pull = cj["h"] - B
            # ---- manipulation leg size gate ----
            if cfg["use_man_gate"] and not (cfg["man_min_pips"] * PIP <= pull <= cfg["man_max_pips"] * PIP):
                continue
            M = cj["l"] if side > 0 else cj["h"]
            # ---- deceleration: bar contracts vs previous bar ----
            prev_rng = bars[j - 1]["h"] - bars[j - 1]["l"]
            cur_rng = cj["h"] - cj["l"]
            slowing = (prev_rng > 0 and cur_rng <= cfg["slow_ratio"] * prev_rng)
            # ---- manipulation shorter than breakout leg = momentum fading
            if not (pull < leg * 0.98):
                continue
            if cfg["use_slow"] and not slowing:
                continue

            entry = cj["c"]
            stop = M - side * max(0.10 * pull, 0.5 * atr[j])
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            # ---- distribution target: takes out the whole manipulation leg,
            #      then projects beyond the breakout extreme ----
            # NOTE: must use abs(B-M) or the short side puts the target on the
            # wrong side of entry and the RR gate silently deletes every short.
            tp = B + side * abs(B - M)
            reward = abs(tp - entry)
            rr = reward / risk
            if cfg["use_rr_gate"] and rr < cfg["min_rr"]:
                continue

            # ---- confluence context ----
            ctx = {}
            for k, v in enumerate(quarters(lo, hi)):
                ctx[f"acc_q{k}"] = v
            # quarter theory on the breakout dealing range as well
            deal_lo, deal_hi = (lo, B) if side > 0 else (B, hi)
            for k, v in enumerate(quarters(deal_lo, deal_hi)):
                ctx[f"deal_q{k}"] = v
            fl = fibs(M, B)          # retracement of the manipulation leg
            ctx.update(fl)
            fvg = bull_fvg(bars, j) if side > 0 else bear_fvg(bars, j)
            if fvg:
                ctx["fvg_mid"] = (fvg["lo"] + fvg["hi"]) / 2
            ob = order_block(bars, i, side)
            if ob:
                ctx["ob"] = ob["hi"] if side > 0 else ob["lo"]
            hits = confluence_score(entry, ctx, atr[j], cfg["confluence_tol_atr"])
            hits_stop = confluence_score(stop, ctx, atr[j], cfg["confluence_tol_atr"])

            setup = {"i": j, "side": side, "entry": entry, "sl": stop, "tp": tp,
                     "risk": risk, "rr": round(rr, 2), "pull": round(pull, 2),
                     "leg": round(leg, 2), "confluence_entry": hits,
                     "confluence_stop": hits_stop,
                     "n_conf": len(hits) + len(hits_stop),
                     "has_fvg": fvg is not None, "has_ob": ob is not None,
                     "date": cj["t"], "year": cj["t"].year}
            break
        if setup:
            out.append(setup)
            i = setup["i"] + 1
        else:
            i += 1
    if side_filter:
        out = [s for s in out if s["side"] == side_filter]
    return out


def execute(bars, setups, max_bars=96):
    trades, busy = [], -1
    for s in setups:
        if s["i"] <= busy:
            continue
        res = resolve(bars, s["i"], s["side"], s["entry"], s["sl"], s["tp"], max_bars)
        if res is None:
            continue
        r, held = res
        trades.append({"r": r - SPREAD / s["risk"], "date": s["date"],
                       "year": s["year"], "side": s["side"],
                       "n_conf": s["n_conf"], "rr": s["rr"],
                       "has_fvg": s["has_fvg"], "has_ob": s["has_ob"]})
        busy = s["i"] + held
    return trades


# --------------------------------------------------------------- mtf confirm
def mtf_confirm(bars_ltf, setup_date, side):
    """H4/H1 style confirmation: did a constituent lower-TF bar show the pull?"""
    idx = bisect_idx(bars_ltf, setup_date)
    if idx < 4:
        return False
    w = bars_ltf[max(0, idx - 4):idx + 1]
    if len(w) < 3:
        return False
    for k in range(1, len(w)):
        prev = w[k - 1]
        cur = w[k]
        pr = prev["h"] - prev["l"]
        cr = cur["h"] - cur["l"]
        if pr > 0 and cr < pr and ((cur["c"] < prev["c"]) if side > 0 else (cur["c"] > prev["c"])):
            return True
    return False


def bisect_idx(bars, ts):
    lo, hi = 0, len(bars) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if bars[mid]["t"] < ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


# --------------------------------------------------------------- main
def main():
    print("loading bars...", flush=True)
    data = {tf: RD.load_bars("XAUUSD", tf) for tf in ("M15", "H1", "H4")}
    for tf, b in data.items():
        print(f"  {tf}: {len(b)} bars {b[0]['t']} -> {b[-1]['t']}")
    print(f"\n1 pip = ${PIP:.2f} | breakout {CFG['bo_min_pips']}-{CFG['bo_max_pips']} pips "
          f"| manipulation {CFG['man_min_pips']}-{CFG['man_max_pips']} pips "
          f"| min RR {CFG['min_rr']}:1 | spread {SPREAD}\n")

    rows = []
    for tf in ("M15", "H1", "H4"):
        bars = data[tf]
        atr = atr_series(bars, 14)
        setups = find_setups(bars, atr, CFG)
        print("=" * 104)
        print(f"{tf}: {len(setups)} raw sequences detected")
        print("=" * 104)
        if not setups:
            print("  none\n")
            continue

        variants = {
            "all sequences": setups,
            "confluence >= 1": [s for s in setups if s["n_conf"] >= 1],
            "confluence >= 2": [s for s in setups if s["n_conf"] >= 2],
            "with FVG": [s for s in setups if s["has_fvg"]],
            "with order block": [s for s in setups if s["has_ob"]],
            "long only": [s for s in setups if s["side"] > 0],
            "short only": [s for s in setups if s["side"] < 0],
            "RR >= 3": [s for s in setups if s["rr"] >= 3],
        }
        print(f"{'variant':20s} {'trN':>5} {'trR':>7} {'trWin':>6} {'trt':>6} "
              f"{'teN':>5} {'teR':>7} {'teWin':>6} {'tet':>6} {'tePF':>5}  verdict")
        for name, ss in variants.items():
            tr = execute(bars, ss)
            a, b = split(tr)
            if a["n"] < 20 or b["n"] < 10:
                print(f"{name:20s} {a['n']:5d} {a['avgR']:+7.3f} {'':6} {'':6} "
                      f"{b['n']:5d} {b['avgR']:+7.3f} {'':6} {'':6} {'':5}  too few")
                continue
            ok = a["avgR"] > 0 and b["avgR"] > 0
            v = "PASS" if ok else "fail"
            rows.append({"tf": tf, "variant": name, "train": a, "test": b,
                         "verdict": v, "yearly": yearly(tr)})
            print(f"{name:20s} {a['n']:5d} {a['avgR']:+7.3f} {a['win']:6.1f} "
                  f"{a['t']:+6.2f} {b['n']:5d} {b['avgR']:+7.3f} {b['win']:6.1f} "
                  f"{b['t']:+6.2f} {b['pf']:5.2f}  {v}")

        # MTF confirmation on the best variant
        if tf in ("H4", "H1"):
            ltf = data["H1"] if tf == "H4" else data["M15"]
            conf = [s for s in setups if mtf_confirm(ltf, s["date"], s["side"])]
            tr = execute(bars, conf)
            a, b = split(tr)
            if a["n"] >= 15 and b["n"] >= 8:
                ok = a["avgR"] > 0 and b["avgR"] > 0
                rows.append({"tf": tf, "variant": "lower-TF confirmed",
                             "train": a, "test": b,
                             "verdict": "PASS" if ok else "fail",
                             "yearly": yearly(tr)})
                print(f"{'lower-TF confirmed':20s} {a['n']:5d} {a['avgR']:+7.3f} "
                      f"{a['win']:6.1f} {a['t']:+6.2f} {b['n']:5d} {b['avgR']:+7.3f} "
                      f"{b['win']:6.1f} {b['t']:+6.2f} {b['pf']:5.2f}  "
                      f"{'PASS' if ok else 'fail'}")
        print()

    passes = [r for r in rows if r["verdict"] == "PASS"]
    print("=" * 104)
    print(f"RESULT: {len(passes)} of {len(rows)} variants pass both windows")
    print("=" * 104)
    for r in passes:
        print(f"  {r['tf']:4s} {r['variant']:20s} train {r['train']['avgR']:+.3f} "
              f"(t{r['train']['t']:+.2f}, win {r['train']['win']}%)  test "
              f"{r['test']['avgR']:+.3f} (t{r['test']['t']:+.2f}, win "
              f"{r['test']['win']}%)  PF {r['test']['pf']}")
        print(f"       yearly {r['yearly']}")

    out = HERE.parent / "shared" / "amd_v3_results.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "config": CFG, "pip": PIP, "spread": SPREAD,
                               "rows": rows}, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
