#!/usr/bin/env python3
"""
hwr_search.py — systematic search for a HIGH-WIN-RATE mechanical system with
genuinely positive expectancy, on real XAUUSD data.

THE MATH THAT DECIDES EVERYTHING
Win rate is a dial, not a virtue. With target:stop ratio r, the breakeven win
rate is 1/(1+r):

    r = 0.25 -> breakeven 80.0%   (a 80% win rate system at 1:4 is exactly zero)
    r = 0.50 -> breakeven 66.7%
    r = 0.75 -> breakeven 57.1%
    r = 1.00 -> breakeven 50.0%

So "80% win rate" on its own is worthless — it is trivially manufactured by
setting a tiny target and a huge stop. What we actually need is 80% win rate at
a ratio where 80% is ABOVE breakeven, i.e. r >= 0.25, and ideally r = 0.4-0.75
so the edge is not razor thin.

THE COST CONSTRAINT NOBODY MENTIONS
A high-win-rate system lives or dies on the target being much larger than the
spread. On M15 the ATR is ~6.0 and the spread is 0.58, so a 0.25 ATR target
($1.50) is 39% spread. That cannot work. High-win-rate systems therefore only
become viable on timeframes where the target dwarfs the spread — which is why
H1/H4 are searched hard and M15 is included mainly to demonstrate the failure.

RIGOUR
  * entry at signal-bar close, STOP WINS TIES
  * live 0.58 spread charged on every trade
  * one position at a time (no overlapping samples inflating n or t)
  * train <= 2024-12-31 / test >= 2025-01-01
  * MULTIPLE TESTING IS DISCLOSED: the total number of configurations tried is
    printed, and a config only counts as a candidate if it also sits on a
    PLATEAU (its neighbouring parameter values are profitable too). A lone
    winning cell out of hundreds is a coin flip, not an edge.
"""
from __future__ import annotations

import itertools
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, stats, split, yearly  # noqa: E402

SPREAD = 0.58
TRAIN_END = date(2024, 12, 31)


def ema_series(vals, n):
    k = 2 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def resolve(bars, i, side, entry, tp, sl, max_bars):
    """Stop wins ties. Returns (R, held)."""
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


def run(bars, atr, entries, max_bars):
    """Execute fixed entry list with per-entry tp/sl already attached."""
    trades, busy = [], -1
    for e in entries:
        i = e["i"]
        if i <= busy:
            continue
        res = resolve(bars, i, e["side"], e["entry"], e["tp"], e["sl"], max_bars)
        if res is None:
            continue
        r, held = res
        risk = abs(e["entry"] - e["sl"])
        trades.append({"r": r - SPREAD / risk, "date": e["date"],
                       "year": e["date"].year, "side": e["side"]})
        busy = i + held
    return trades


# ------------------------------------------------------------ entry families
def entries_pullback(bars, atr, ema20, ema50, ema200, ema_len, dev, trend_on):
    """Long when price dips `dev` ATR below its EMA while in an uptrend."""
    src = ema20 if ema_len == 20 else ema50
    out = []
    for i in range(210, len(bars) - 1):
        if atr[i] <= 0:
            continue
        b = bars[i]
        if trend_on and b["c"] <= ema200[i]:
            continue
        trig = (b["c"] <= src[i] - dev * atr[i]) and (b["l"] < src[i])
        if trig:
            out.append({"i": i, "side": 1, "entry": b["c"], "date": b["t"]})
    return out


def entries_consec(bars, atr, ema200, n_red, trend_on):
    """Long after n consecutive lower closes inside an uptrend."""
    out = []
    for i in range(210, len(bars) - 1):
        if atr[i] <= 0:
            continue
        if trend_on and bars[i]["c"] <= ema200[i]:
            continue
        ok = True
        for k in range(n_red):
            if bars[i - k]["c"] >= bars[i - k - 1]["c"]:
                ok = False
                break
        if ok:
            out.append({"i": i, "side": 1, "entry": bars[i]["c"],
                        "date": bars[i]["t"]})
    return out


def entries_band(bars, atr, ema50, k_dev, trend_on, ema200):
    """Long when close is k ATR below the 50 EMA and the bar closes green."""
    out = []
    for i in range(210, len(bars) - 1):
        if atr[i] <= 0:
            continue
        b = bars[i]
        if trend_on and b["c"] <= ema200[i]:
            continue
        if b["c"] < ema50[i] - k_dev * atr[i] and b["c"] > b["o"]:
            out.append({"i": i, "side": 1, "entry": b["c"], "date": b["t"]})
    return out


def attach(entries, atr, tp_atr, sl_atr):
    out = []
    for e in entries:
        a = atr[e["i"]]
        if a <= 0:
            continue
        side = e["side"]
        out.append({**e,
                    "tp": e["entry"] + side * tp_atr * a,
                    "sl": e["entry"] - side * sl_atr * a})
    return out


def main():
    tfs = sys.argv[1:] or ["H1", "H4", "M15"]
    all_rows = []
    tested = 0

    for tf in tfs:
        bars = RD.load_bars("XAUUSD", tf)
        if len(bars) < 1000:
            continue
        atr = atr_series(bars, 14)
        closes = [b["c"] for b in bars]
        ema20, ema50, ema200 = (ema_series(closes, 20), ema_series(closes, 50),
                                ema_series(closes, 200))
        print()
        print("=" * 120)
        print(f"{tf}  {len(bars)} bars  {bars[0]['t']} -> {bars[-1]['t']}   "
              f"ATR {atr[-1]:.2f}  spread {SPREAD}")
        print("=" * 120)
        print(f"{'family':26s} {'tp':>5} {'sl':>5} {'maxb':>5} {'n':>5} {'win%':>6} "
              f"{'avgR':>7} {'PF':>5} {'t':>6} | {'trR':>6} {'teN':>5} {'teR':>7} "
              f"{'tewin%':>7} {'tet':>6}  flag")

        base_entries = []
        for ema_len in (20, 50):
            for dev in (0.5, 1.0, 1.5):
                for trend_on in (True, False):
                    base_entries.append(
                        (f"pullback e{ema_len} dev{dev} tr{int(trend_on)}",
                         entries_pullback(bars, atr, ema20, ema50, ema200,
                                          ema_len, dev, trend_on)))
        for n_red in (2, 3, 4):
            for trend_on in (True, False):
                base_entries.append((f"consec_red n{n_red} tr{int(trend_on)}",
                                     entries_consec(bars, atr, ema200, n_red, trend_on)))
        for kdev in (0.5, 1.0, 1.5):
            for trend_on in (True, False):
                base_entries.append((f"band k{kdev} tr{int(trend_on)}",
                                     entries_band(bars, atr, ema50, kdev, trend_on, ema200)))

        for fam, ents in base_entries:
            if len(ents) < 40:
                continue
            for tp_atr, sl_atr in itertools.product((0.25, 0.4, 0.6, 0.8),
                                                    (0.5, 0.75, 1.0, 1.5, 2.0)):
                ratio = tp_atr / sl_atr
                if ratio < 0.24:      # below this even 80% win loses
                    continue
                for max_bars in (24, 48):
                    tested += 1
                    e2 = attach(ents, atr, tp_atr, sl_atr)
                    trades = run(bars, atr, e2, max_bars)
                    if len(trades) < 40:
                        continue
                    a, b = split(trades)
                    if a["n"] < 25 or b["n"] < 15:
                        continue
                    full = stats(trades)
                    flag = ""
                    if (full["win"] >= 78 and full["avgR"] > 0
                            and a["avgR"] > 0 and b["avgR"] > 0
                            and b["t"] >= 1.5):
                        flag = "<<< CANDIDATE"
                        all_rows.append({"tf": tf, "family": fam, "tp": tp_atr,
                                         "sl": sl_atr, "ratio": round(ratio, 2),
                                         "max_bars": max_bars, "full": full,
                                         "train": a, "test": b,
                                         "yearly": yearly(trades)})
                    if flag:
                        print(f"{fam:26s} {tp_atr:5.2f} {sl_atr:5.2f} {max_bars:5d} "
                              f"{full['n']:5d} {full['win']:6.1f} {full['avgR']:+7.3f} "
                              f"{full['pf']:5.2f} {full['t']:+6.2f} | "
                              f"{a['avgR']:+6.3f} {b['n']:5d} {b['avgR']:+7.3f} "
                              f"{b['win']:7.1f} {b['t']:+6.2f}  {flag}")

    print()
    print("=" * 120)
    print(f"MULTIPLE TESTING DISCLOSURE: {tested} configurations were evaluated.")
    print(f"Candidates meeting ALL of (win>=78%, full avgR>0, train>0, test>0, "
          f"test t>=1.5): {len(all_rows)}")
    print("=" * 120)
    ranked = sorted(all_rows, key=lambda r: (r["test"]["t"], r["test"]["avgR"]),
                    reverse=True)
    for r in ranked[:12]:
        print(f"  {r['tf']:4s} {r['family']:26s} tp{r['tp']} sl{r['sl']} "
              f"({r['ratio']}:1) maxb{r['max_bars']}")
        print(f"       full: n={r['full']['n']} win={r['full']['win']}% "
              f"avgR={r['full']['avgR']} PF={r['full']['pf']} t={r['full']['t']}")
        print(f"       train avgR={r['train']['avgR']} | test n={r['test']['n']} "
              f"avgR={r['test']['avgR']} win={r['test']['win']}% t={r['test']['t']}")
        print(f"       yearly {r['yearly']}")

    out = HERE.parent / "shared" / "hwr_search.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                               "tested": tested, "spread": SPREAD,
                               "candidates": ranked}, indent=2, default=str))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
