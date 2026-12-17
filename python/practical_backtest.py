#!/usr/bin/env python3
"""practical_backtest.py — turn the momentum finding into a real equity curve.

Reports what actually matters: compounded CAGR, max drawdown, Sharpe, and the
contribution of each year. Also isolates how much of the return is gold's bull
market (beta) vs the momentum timing (skill), by comparing against buy-and-hold.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdhl_edge as P

START_EQ = 1000.0


def atr(d1, i, n=14):
    trs = []
    for j in range(max(1, i - n + 1), i + 1):
        h, l, pc = d1[j]["h"], d1[j]["l"], d1[j - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def run(d1, lb=60, hold=5, risk_pct=1.0, long_only=False, sl_atr=2.0):
    eq = START_EQ
    peak = eq
    maxdd = 0.0
    trades = []
    i = lb
    while i < len(d1) - hold:
        past = d1[i]["c"] - d1[i - lb]["c"]
        if past == 0:
            i += 1
            continue
        pos = 1 if past > 0 else -1
        if long_only and pos < 0:
            i += 1
            continue
        a = atr(d1, i)
        if a <= 0:
            i += 1
            continue
        entry = d1[i]["c"]
        # walk forward up to `hold` days, honour an ATR stop
        stop = entry - sl_atr * a if pos > 0 else entry + sl_atr * a
        exit_px = d1[i + hold]["c"]
        for j in range(i + 1, min(i + hold + 1, len(d1))):
            if pos > 0 and d1[j]["l"] <= stop:
                exit_px = stop
                break
            if pos < 0 and d1[j]["h"] >= stop:
                exit_px = stop
                break
        pnl_pts = (exit_px - entry) * pos - 0.53
        # risk position so that a full stop = risk_pct of equity
        risk_pts = abs(entry - stop)
        units = (eq * risk_pct / 100.0) / risk_pts if risk_pts > 0 else 0
        pnl = pnl_pts * units
        eq += pnl
        peak = max(peak, eq)
        maxdd = max(maxdd, (peak - eq) / peak)
        trades.append({"date": str(d1[i]["t"])[:10], "pnl": pnl, "eq": eq,
                       "pos": pos, "year": str(d1[i]["t"])[:4]})
        i += hold
    return eq, maxdd, trades


def summarize(name, eq, maxdd, trades, d1):
    years = (d1[-1]["t"] - d1[0]["t"]).days / 365.25
    cagr = (eq / START_EQ) ** (1 / years) - 1 if eq > 0 else -1
    rets = [t["pnl"] / START_EQ for t in trades]
    m = sum(rets) / len(rets) if rets else 0
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1)) if len(rets) > 1 else 0
    sharpe = (m / sd) * math.sqrt(len(rets) / years) if sd else 0
    print(f"\n{name}")
    print(f"  final equity ${eq:.0f} from ${START_EQ:.0f} over {years:.1f}y")
    print(f"  CAGR {cagr*100:+.1f}%   maxDD {maxdd*100:.1f}%   Sharpe {sharpe:.2f}   "
          f"trades {len(trades)}")
    yrp = {}
    for t in trades:
        yrp[t["year"]] = yrp.get(t["year"], 0.0) + t["pnl"]
    print("  yearly pnl: " + "  ".join(f"{y}:{v:+.0f}" for y, v in sorted(yrp.items())))


def buy_hold(d1):
    shares = START_EQ / d1[0]["c"]
    eq = START_EQ
    peak = eq
    maxdd = 0
    for b in d1:
        eq = b["c"] * shares
        peak = max(peak, eq)
        maxdd = max(maxdd, (peak - eq) / peak)
    years = (d1[-1]["t"] - d1[0]["t"]).days / 365.25
    cagr = (eq / START_EQ) ** (1 / years) - 1
    print(f"\nBUY & HOLD (benchmark)")
    print(f"  final equity ${eq:.0f}  CAGR {cagr*100:+.1f}%  maxDD {maxdd*100:.1f}%")


def main():
    d1 = P.norm(P.mt5_connector.get_bars("XAUUSD", "D1", 2000))
    print(f"D1 {len(d1)} bars {d1[0]['t'].date()} -> {d1[-1]['t'].date()}")

    for lb, hold, lo in ((60, 5, False), (60, 5, True), (90, 5, True),
                         (120, 5, False), (60, 10, True), (60, 20, True)):
        eq, dd, tr = run(d1, lb, hold, 1.0, lo)
        summarize(f"momentum lb={lb}d hold={hold}d "
                  f"{'long-only' if lo else 'long/short'} risk=1%", eq, dd, tr, d1)

    buy_hold(d1)


if __name__ == "__main__":
    main()
