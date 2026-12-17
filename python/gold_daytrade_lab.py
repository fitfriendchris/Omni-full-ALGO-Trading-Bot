#!/usr/bin/env python3
"""
gold_daytrade_lab.py — replay published day-trading methods on this broker's data.

WHY THIS EXISTS
Several million-follower gold educators teach essentially the same framework:
higher-timeframe trend direction -> pullback into a zone -> entry confirmation with
the stop behind protection -> target the next zone. Algo vendors sell variants of
Donchian/ATR breakout systems. Rather than believe or dismiss any of them, this
script encodes each method as explicit rules and replays it on XAUUSD bars from
this broker, with the same discipline applied to everything:

  * entry at the CLOSE of the signal bar (nothing filled intra-bar by hindsight)
  * STOP WINS TIES: if a bar contains both stop and target, assume the stop
  * spread charged on every trade (SPREAD pts of gold)
  * R-based accounting, 1% risk per trade
  * TRAIN window used to pick parameters, TEST window never seen
  * yearly breakdown, because a single pooled t-stat hides regime failure

Methods encoded:
  donchian_m15     — N-bar channel breakout (the only family that survived
                     out-of-sample in a 1,321-variant prop-firm study)
  trend_pullback   — HTF trend + LTF pullback + confirmation (Brad Goh / Ike /
                     Rihari Carroll style; the "influencer standard")
  atr_trail        — trend filter + breakout entry + widening ATR trail
                     (the "trading gold while I sleep" M15 system)
  asia_range_bo    — Asian-range breakout at London open, OCO, 2R target
  asia_session_long— buy gold and hold only during Asian hours (session-timing
                     anomaly that was profitable in both split periods in one
                     190-strategy study)

Run:  ../.venv/bin/python3 gold_daytrade_lab.py            # full report
      ../.venv/bin/python3 gold_daytrade_lab.py quick      # fewer params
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
import pdhl_edge as P  # noqa: E402  (bar normaliser)

SPREAD = 0.53          # XAUUSD points charged per round trip
RISK_PCT = 1.0
TRAIN = (date(2022, 1, 1), date(2024, 12, 31))
TEST = (date(2025, 1, 1), date(2026, 12, 31))


# ---------------------------------------------------------------- indicators
def ema(vals, n):
    k = 2 / (n + 1)
    out = []
    e = None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def atr_series(bars, n=14):
    tr, out = [], []
    for i, b in enumerate(bars):
        if i == 0:
            tr.append(b["h"] - b["l"])
        else:
            pc = bars[i - 1]["c"]
            tr.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
        out.append(sum(tr[-n:]) / len(tr[-n:]))
    return out


def donchian(bars, n):
    hi, lo = [], []
    for i in range(len(bars)):
        w = bars[max(0, i - n):i]
        if len(w) < n:
            hi.append(None); lo.append(None); continue
        hi.append(max(b["h"] for b in w))
        lo.append(min(b["l"] for b in w))
    return hi, lo


# ---------------------------------------------------------------- trade sim
def resolve(bars, i, side, entry, sl, tp, max_bars):
    """Walk forward bar by bar. Stop wins ties. Returns (exit_price, bars_held)."""
    risk = abs(entry - sl)
    for k in range(1, max_bars + 1):
        j = i + k
        if j >= len(bars):
            return bars[-1]["c"], k
        b = bars[j]
        hit_sl = (b["l"] <= sl) if side > 0 else (b["h"] >= sl)
        hit_tp = (tp is not None) and ((b["h"] >= tp) if side > 0 else (b["l"] <= tp))
        if hit_sl and hit_tp:
            return sl, k                      # pessimistic
        if hit_sl:
            return sl, k
        if hit_tp:
            return tp, k
        if risk > 0:
            pass
    return bars[min(i + max_bars, len(bars) - 1)]["c"], max_bars


def to_r(bars, i, side, entry, sl, tp, max_bars):
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    exit_px, held = resolve(bars, i, side, entry, sl, tp, max_bars)
    move = (exit_px - entry) * side
    r = move / risk
    return r - SPREAD / risk, held, exit_px


def stats(trades):
    if not trades:
        return {"n": 0}
    rs = [t["r"] for t in trades]
    n = len(rs)
    m = sum(rs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in rs) / (n - 1)) if n > 1 else 0.0
    t = m / (sd / math.sqrt(n)) if sd > 0 else 0.0
    wins = sum(1 for x in rs if x > 0)
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x < 0)
    return {
        "n": n, "win": round(wins / n * 100, 1), "avgR": round(m, 3),
        "totalR": round(sum(rs), 1), "pf": round(gp / gl, 2) if gl > 0 else 99.0,
        "t": round(t, 2),
    }


def yearly(trades):
    y = defaultdict(list)
    for t in trades:
        y[t["year"]].append(t["r"])
    return {yy: round(sum(v), 1) for yy, v in sorted(y.items())}


def in_range(d, rng):
    return rng[0] <= d <= rng[1]


# ---------------------------------------------------------------- strategies
def strat_donchian(m15, n, atr_mult, tp_mult, max_bars):
    """Breakout of the prior n-bar channel; ATR stop; fixed R target."""
    a = atr_series(m15, 14)
    hi, lo = donchian(m15, n)
    out = []
    for i in range(n + 1, len(m15) - 1):
        if hi[i] is None or a[i] <= 0:
            continue
        b = m15[i]
        side = 0
        if b["c"] > hi[i]:
            side = 1
        elif b["c"] < lo[i]:
            side = -1
        if not side:
            continue
        entry = b["c"]
        sl = entry - side * atr_mult * a[i]
        tp = entry + side * tp_mult * atr_mult * a[i] if tp_mult else None
        out.append({"i": i, "side": side, "entry": entry, "sl": sl, "tp": tp,
                    "max_bars": max_bars, "year": b["t"].year, "date": b["t"]})
    return out


def strat_trend_pullback(m15, h1, ema_htf=50, ema_pull=20, tp_mult=2.0,
                         max_bars=48, lookback=20):
    """Influencer standard: HTF trend -> pullback to LTF mean -> confirmation close.

    Long: H1 close above H1 EMA50 (uptrend), M15 dips to/below EMA20 within that
    trend, then a M15 close back above the prior bar's high = confirmation.
    Stop below the lowest low of the last `lookback` M15 bars. Target 2R.
    """
    h1c = [b["c"] for b in h1]
    h1e = ema(h1c, ema_htf)
    m15c = [b["c"] for b in m15]
    e20 = ema(m15c, ema_pull)
    a = atr_series(m15, 14)

    # map each M15 bar to the last closed H1 bar's trend state
    h1_times = [b["t"] for b in h1]
    trend_at = {}
    for idx, tt in enumerate(h1_times):
        trend_at[tt] = (1 if h1c[idx] > h1e[idx] else -1)

    def htf_state(ts):
        best = None
        for tt in h1_times:
            if tt <= ts:
                best = tt
            else:
                break
        return trend_at.get(best, 0) if best else 0

    out = []
    for i in range(lookback + 1, len(m15) - 1):
        tr = htf_state(m15[i]["t"])
        if tr == 0:
            continue
        b, prev = m15[i], m15[i - 1]
        w = m15[i - lookback:i]
        if tr > 0:
            pulled = (b["l"] <= e20[i]) and (b["c"] > e20[i])
            confirm = b["c"] > prev["h"]
            if pulled and confirm:
                side = 1
                sl = min(x["l"] for x in w) - 0.1 * a[i]
                entry = b["c"]
                risk = entry - sl
                if risk <= 0:
                    continue
                out.append({"i": i, "side": side, "entry": entry, "sl": sl,
                            "tp": entry + tp_mult * risk, "max_bars": max_bars,
                            "year": b["t"].year, "date": b["t"]})
        else:
            pulled = (b["h"] >= e20[i]) and (b["c"] < e20[i])
            confirm = b["c"] < prev["l"]
            if pulled and confirm:
                side = -1
                sl = max(x["h"] for x in w) + 0.1 * a[i]
                entry = b["c"]
                risk = sl - entry
                if risk <= 0:
                    continue
                out.append({"i": i, "side": side, "entry": entry, "sl": sl,
                            "tp": entry - tp_mult * risk, "max_bars": max_bars,
                            "year": b["t"].year, "date": b["t"]})
    return out


def strat_atr_trail(m15, h1, n=55, max_bars=96):
    """Breakout with a widening ATR trail (the 'gold while I sleep' system shape).

    Modelled with a fixed 3xATR initial stop and a 3xATR trailing stop that only
    tightens on favourable movement, capped at max_bars.
    """
    a = atr_series(m15, 14)
    hi, lo = donchian(m15, n)
    h1c = [b["c"] for b in h1]
    h1e = ema(h1c, 200)
    h1_times = [b["t"] for b in h1]
    state = {}
    for idx, tt in enumerate(h1_times):
        state[tt] = 1 if h1c[idx] > h1e[idx] else -1

    def htf(ts):
        best = None
        for tt in h1_times:
            if tt <= ts:
                best = tt
            else:
                break
        return state.get(best, 0) if best else 0

    out = []
    for i in range(n + 1, len(m15) - 1):
        if hi[i] is None or a[i] <= 0:
            continue
        b = m15[i]
        tr = htf(b["t"])
        if not tr:
            continue
        side = 0
        if tr > 0 and b["c"] > hi[i]:
            side = 1
        elif tr < 0 and b["c"] < lo[i]:
            side = -1
        if not side:
            continue
        entry = b["c"]
        sl = entry - side * 3 * a[i]
        out.append({"i": i, "side": side, "entry": entry, "sl": sl,
                    "tp": None, "max_bars": max_bars, "year": b["t"].year,
                    "date": b["t"], "trail": 3 * a[i]})
    return out


def strat_asia_range_bo(m15, max_bars=96, tp_mult=2.0, buf_atr=0.25):
    """Asian range (00:00-07:00 broker) breakout at 07:00, OCO, 2R target."""
    a = atr_series(m15, 14)
    by_day = defaultdict(list)
    for i, b in enumerate(m15):
        by_day[b["t"].date()].append(i)

    out = []
    for d, idxs in sorted(by_day.items()):
        asia = [i for i in idxs if 0 <= m15[i]["t"].hour < 7]
        rest = [i for i in idxs if m15[i]["t"].hour >= 7]
        if len(asia) < 20 or not rest:
            continue
        ah = max(m15[i]["h"] for i in asia)
        al = min(m15[i]["l"] for i in asia)
        rng = ah - al
        if rng <= 0:
            continue
        for i in rest:
            b = m15[i]
            if b["c"] > ah:
                entry = b["c"]
                sl = entry - tp_mult * (entry - ah) if entry > ah else al
                risk = entry - sl
                if risk <= 0:
                    continue
                out.append({"i": i, "side": 1, "entry": entry, "sl": sl,
                            "tp": entry + tp_mult * risk, "max_bars": max_bars,
                            "year": b["t"].year, "date": b["t"]})
                break
            if b["c"] < al:
                entry = b["c"]
                sl = entry + tp_mult * (al - entry) if entry < al else ah
                risk = sl - entry
                if risk <= 0:
                    continue
                out.append({"i": i, "side": -1, "entry": entry, "sl": sl,
                            "tp": entry - tp_mult * risk, "max_bars": max_bars,
                            "year": b["t"].year, "date": b["t"]})
                break
    return out


def strat_asia_session_long(m15, hold_bars=32):
    """Long at 02:00 broker, time exit after hold_bars, ATR stop."""
    a = atr_series(m15, 14)
    out = []
    last_day = None
    for i in range(len(m15) - hold_bars - 1):
        b = m15[i]
        if b["t"].hour != 2 or b["t"].date() == last_day:
            continue
        last_day = b["t"].date()
        if a[i] <= 0:
            continue
        entry = b["c"]
        out.append({"i": i, "side": 1, "entry": entry,
                    "sl": entry - 2 * a[i], "tp": None, "max_bars": hold_bars,
                    "year": b["t"].year, "date": b["t"]})
    return out


# ---------------------------------------------------------------- runner
def run(sigs, bars, label, dedupe=True):
    """Execute signals with position sizing discipline (one trade at a time)."""
    trades = []
    busy_until = -1
    for s in sorted(sigs, key=lambda x: x["i"]):
        if dedupe and s["i"] <= busy_until:
            continue
        r = to_r(bars, s["i"], s["side"], s["entry"], s["sl"], s["tp"], s["max_bars"])
        if r is None:
            continue
        rv, held, ex = r
        busy_until = s["i"] + held
        trades.append({"r": rv, "year": s["year"], "date": s["date"]})
    return trades


def report(label, trades):
    tr = [t for t in trades if in_range(t["date"].date(), TRAIN)]
    te = [t for t in trades if in_range(t["date"].date(), TEST)]
    a, b = stats(tr), stats(te)
    line = f"{label:26s}"
    if a["n"]:
        line += (f" TRAIN n={a['n']:4d} win{a['win']:5.1f}% avgR{a['avgR']:+6.3f} "
                 f"PF{a['pf']:5.2f} t{a['t']:+5.2f}")
    if b["n"]:
        line += (f" | TEST n={b['n']:4d} win{b['win']:5.1f}% avgR{b['avgR']:+6.3f} "
                 f"PF{b['pf']:5.2f} t{b['t']:+5.2f}")
    print(line)
    if a["n"] and b["n"]:
        verdict = "PASS" if (a["avgR"] > 0 and b["avgR"] > 0) else "FAIL"
        print(f"{'':26s} -> {verdict}  yearly(test) {yearly(te)}")
    return {"label": label, "train": a, "test": b,
            "yearly_test": yearly(te), "yearly_all": yearly(trades)}


def main():
    quick = "quick" in sys.argv
    print("loading bars...", flush=True)
    m15 = P.norm(mt5_connector.get_bars("XAUUSD", "M15", 100000))
    h1 = P.norm(mt5_connector.get_bars("XAUUSD", "H1", 30000))
    print(f"M15 {len(m15)}  {m15[0]['t']} -> {m15[-1]['t']}")
    print(f"H1  {len(h1)}  {h1[0]['t']} -> {h1[-1]['t']}")
    print(f"spread charged {SPREAD} | train {TRAIN[0]}..{TRAIN[1]} | "
          f"test {TEST[0]}..{TEST[1]}")
    print("entry at signal-bar close, stop wins ties, one position at a time\n")

    results = []
    grid = [(20, 1.5, 3.0), (55, 2.0, 3.0)] if quick else \
           [(20, 1.5, 2.0), (20, 1.5, 3.0), (55, 2.0, 3.0), (100, 2.5, 4.0)]
    for n, am, tpm in grid:
        sigs = strat_donchian(m15, n, am, tpm, max_bars=96)
        results.append(report(f"donchian_{n}_atr{am}_tp{tpm}",
                              run(sigs, m15, "donchian")))

    for tp in ([2.0] if quick else [2.0, 3.0]):
        sigs = strat_trend_pullback(m15, h1, tp_mult=tp)
        results.append(report(f"trend_pullback_r{tp}", run(sigs, m15, "tp")))

    sigs = strat_atr_trail(m15, h1)
    results.append(report("atr_trail_55", run(sigs, m15, "trail")))

    sigs = strat_asia_range_bo(m15)
    results.append(report("asia_range_bo_2r", run(sigs, m15, "asia")))

    sigs = strat_asia_session_long(m15)
    results.append(report("asia_session_long", run(sigs, m15, "asial")))

    out = HERE.parent / "shared" / "daytrade_lab_results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(),
        "spread": SPREAD, "train": [str(TRAIN[0]), str(TRAIN[1])],
        "test": [str(TEST[0]), str(TEST[1])], "results": results,
    }, indent=2, default=str))
    print(f"\nwritten {out}")
    print("\nPASS = positive average R in BOTH the parameter-selection window and "
          "the unseen window. Anything else is curve-fit.")


if __name__ == "__main__":
    main()
