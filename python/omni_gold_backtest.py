"""
omni_gold_backtest.py — Baseline vs new precision-engine backtest for XAUUSD.

Fetches ≥2 years of XAUUSD history and compares:
  - Baseline: simple D1 bias + H4 structure + OB/FVG entries
  - New:      omni_gold_engine swing bias + M15 setup zones + M5 triggers

Reports per-bucket:
  win rate, profit factor, avg R, max drawdown, expectancy, total trades.

Run: python omni_gold_backtest.py
"""

from __future__ import annotations

import bisect
import json
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

try:
    import pandas as pd  # only needed for the yfinance proxy path
except ImportError:
    pd = None

try:
    import yfinance as yf
except ImportError:
    yf = None  # only needed for the proxy fallback

# Ensure project python/ is importable
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from omni_gold_engine import (
    Bar, _atr, bars_from_raw, compute_swing_bias, find_fvgs,
    find_m15_setups, find_m5_triggers, find_order_blocks, mark_fvg_mitigations,
)

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────────────────────
# Walk helpers: time-true cutoffs + bias memoization
# ──────────────────────────────────────────────────────────────────────────────

_BIAS_CACHE: dict[tuple, dict] = {}


_TIMES_CACHE: dict[int, list] = {}


def times_of(bars: list[Bar]) -> list:
    """Cached ascending time list for a bars sequence."""
    key = id(bars)
    hit = _TIMES_CACHE.get(key)
    if hit is None or len(hit) != len(bars):
        hit = [b.time for b in bars]
        _TIMES_CACHE[key] = hit
    return hit


def bars_up_to(bars: list[Bar], t, keep: int) -> list[Bar]:
    """Last `keep` bars whose time <= t (no look-ahead)."""
    idx = bisect.bisect_right(times_of(bars), t)
    return bars[max(0, idx - keep):idx]


def get_bias(d1_bars: list[Bar], h4_bars: list[Bar]) -> dict:
    """Memoized compute_swing_bias keyed by the window end times."""
    key = (len(d1_bars), d1_bars[-1].time, len(h4_bars), h4_bars[-1].time)
    hit = _BIAS_CACHE.get(key)
    if hit is None:
        hit = compute_swing_bias(d1_bars, h4_bars)
        _BIAS_CACHE[key] = hit
    return hit

TICKER = "GC=F"  # COMEX Gold futures; yfinance proxy for XAUUSD
DATA_DIR = ROOT / "python" / "data"
# Day-trade bucket walk window (months of M15 bars to evaluate)
DAY_WINDOW_MONTHS = 12
OUTPUT_DIR = ROOT / "python" / "omni_gold_results"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ──────────────────────────────────────────────────────────────────────────────
# Data fetching
# ──────────────────────────────────────────────────────────────────────────────

def load_mt5_csv(path: Path, max_bars: Optional[int] = None) -> list[Bar]:
    """Load an MT5-exported OHLC CSV (time,open,high,low,close,volume; time 'Y.m.d H:M:S')."""
    if not path.exists():
        log.warning("MT5 CSV missing: %s", path)
        return []
    bars: list[Bar] = []
    with open(path) as f:
        header = f.readline()
        for line in f:
            parts = line.strip().split(",")
            if len(parts) < 5:
                continue
            try:
                t = datetime.strptime(parts[0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=timezone.utc)
                bars.append(Bar(
                    time=t,
                    open=float(parts[1]),
                    high=float(parts[2]),
                    low=float(parts[3]),
                    close=float(parts[4]),
                    volume=int(float(parts[5])) if len(parts) > 5 else 0,
                ))
            except ValueError:
                continue
    if max_bars and len(bars) > max_bars:
        bars = bars[-max_bars:]
    log.info("Loaded %d bars from %s", len(bars), path.name)
    return bars

def fetch_yf(ticker: str, interval: str, period: str = "2y") -> list[Bar]:
    """Download from yfinance and convert to Bar list (oldest first)."""
    log.info("Downloading %s %s (%s)...", ticker, interval, period)
    df = yf.download(ticker, period=period, interval=interval, progress=False, auto_adjust=True)
    if df.empty:
        return []
    # yfinance 1.3+ may return MultiIndex columns for single ticker
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.dropna()
    bars: list[Bar] = []
    for idx, row in df.iterrows():
        t = idx.to_pydatetime().replace(tzinfo=timezone.utc) if idx.tzinfo is None else idx.to_pydatetime()
        bars.append(Bar(
            time=t,
            open=float(row["Open"]),
            high=float(row["High"]),
            low=float(row["Low"]),
            close=float(row["Close"]),
            volume=int(row.get("Volume", 0)),
        ))
    log.info("  → %d bars", len(bars))
    return bars


def resample_to_h4(bars: list[Bar]) -> list[Bar]:
    """Resample H1 bars to H4 if yfinance H4 unavailable."""
    if not bars:
        return []
    out: list[Bar] = []
    cur: Bar = bars[0]
    for b in bars[1:]:
        if b.time.hour // 4 != cur.time.hour // 4 or b.time.day != cur.time.day:
            out.append(cur)
            cur = b
        else:
            cur = Bar(
                time=cur.time,
                open=cur.open,
                high=max(cur.high, b.high),
                low=min(cur.low, b.low),
                close=b.close,
                volume=cur.volume + b.volume,
            )
    out.append(cur)
    return out


def resample_to_d1(bars: list[Bar]) -> list[Bar]:
    if not bars:
        return []
    out: list[Bar] = []
    cur = bars[0]
    for b in bars[1:]:
        if b.time.date() != cur.time.date():
            out.append(cur)
            cur = b
        else:
            cur = Bar(
                time=cur.time,
                open=cur.open,
                high=max(cur.high, b.high),
                low=min(cur.low, b.low),
                close=b.close,
                volume=cur.volume + b.volume,
            )
    out.append(cur)
    return out


def resample_to_w1(bars: list[Bar]) -> list[Bar]:
    if not bars:
        return []
    out: list[Bar] = []
    cur = bars[0]
    for b in bars[1:]:
        if b.time.isocalendar().week != cur.time.isocalendar().week:
            out.append(cur)
            cur = b
        else:
            cur = Bar(
                time=cur.time,
                open=cur.open,
                high=max(cur.high, b.high),
                low=min(cur.low, b.low),
                close=b.close,
                volume=cur.volume + b.volume,
            )
    out.append(cur)
    return out


# ──────────────────────────────────────────────────────────────────────────────
# Swing bucket: D1/H4 hold on H4 bars
# ──────────────────────────────────────────────────────────────────────────────

def swing_signal(d1_bars: list[Bar], h4_bars: list[Bar]) -> dict:
    """Swing trade aligned with D1/H4 bias, entering on H4 OB/FVG retest."""
    if len(d1_bars) < 30 or len(h4_bars) < 30:
        return {"direction": "NONE"}
    bias = get_bias(d1_bars, h4_bars)
    direction = bias["direction"]
    if direction == "NEUTRAL" or bias["score"] < 60:
        return {"direction": "NONE"}

    # Look for H4 unmitigated OB/FVG aligned with bias for entry
    obs = find_order_blocks(h4_bars, displacement_atr_mult=1.0)
    fvgs = find_fvgs(h4_bars, min_size_atr_frac=0.03)
    mark_fvg_mitigations(h4_bars, fvgs)
    atr = _atr(h4_bars, 14)

    for ob in obs:
        if ob.mitigated or ob.side != direction:
            continue
        entry = ob.body_top if direction == "BULL" else ob.body_bot
        sl = ob.bot - atr * 0.2 if direction == "BULL" else ob.top + atr * 0.2
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        tp = entry + 2.5 * risk if direction == "BULL" else entry - 2.5 * risk
        return {"direction": direction, "entry": entry, "sl": sl, "tp": tp,
                "entry_type": "H4_OB", "rr": 2.5, "bias_score": bias["score"]}

    for fvg in fvgs:
        if fvg.mitigated or fvg.side != direction:
            continue
        entry = fvg.consequent_encroachment
        sl = fvg.bot - atr * 0.2 if direction == "BULL" else fvg.top + atr * 0.2
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        tp = entry + 2.5 * risk if direction == "BULL" else entry - 2.5 * risk
        return {"direction": direction, "entry": entry, "sl": sl, "tp": tp,
                "entry_type": "H4_FVG", "rr": 2.5, "bias_score": bias["score"]}

    return {"direction": "NONE"}


# ──────────────────────────────────────────────────────────────────────────────
# Baseline strategy (simple D1 bias + H4 structure + OB/FVG entries)
# ──────────────────────────────────────────────────────────────────────────────

# Tunable engine knobs (grid-searched; nothing here touches live rules.json)
CFG = {
    "killzone": True,        # London 07-11 UTC + NY 13:30-17:00 UTC only
    "rr": 2.0,               # reward:risk
    "cooldown_bars": 0,      # M15 bars to wait after a signal before the next
    "min_score": 40,         # min bias score to trade
}

LONDON_KZ = ((7, 0), (11, 0))
NY_KZ = ((13, 30), (17, 0))


def in_killzone(t: datetime) -> bool:
    hm = t.hour * 60 + t.minute
    lo, hi = LONDON_KZ
    lo2, hi2 = NY_KZ
    return (lo[0] * 60 + lo[1] <= hm < hi[0] * 60 + hi[1]) or \
           (lo2[0] * 60 + lo2[1] <= hm < hi2[0] * 60 + hi2[1])


def baseline_signal(d1_bars: list[Bar], h4_bars: list[Bar], m15_bars: list[Bar]) -> dict:
    """Return baseline trade decision or None."""
    if len(d1_bars) < 30 or len(h4_bars) < 30 or len(m15_bars) < 30:
        return {"direction": "NONE"}

    bias = get_bias(d1_bars, h4_bars)
    direction = bias["direction"]
    if direction == "NEUTRAL" or bias["score"] < 45:
        return {"direction": "NONE"}

    obs = find_order_blocks(m15_bars, displacement_atr_mult=1.0)
    fvgs = find_fvgs(m15_bars, min_size_atr_frac=0.03)
    mark_fvg_mitigations(m15_bars, fvgs)
    atr = _atr(m15_bars, 14)

    # Most recent unmitigated setup aligned with bias (formed within last 6 bars)
    fresh = 6
    for ob in obs:
        if ob.mitigated or ob.side != direction:
            continue
        if len(m15_bars) - 1 - ob.break_idx > fresh:
            continue
        entry = ob.body_top if direction == "BULL" else ob.body_bot
        sl = ob.bot - atr * 0.2 if direction == "BULL" else ob.top + atr * 0.2
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        tp = entry + 2.0 * risk if direction == "BULL" else entry - 2.0 * risk
        return {
            "direction": direction,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "entry_type": "OB_BREAKER" if ob.breaker else "OB_MITIGATION",
            "rr": 2.0,
            "bias_score": bias["score"],
        }

    for fvg in fvgs:
        if fvg.mitigated or fvg.side != direction:
            continue
        if len(m15_bars) - 1 - fvg.middle_idx > fresh:
            continue
        entry = fvg.consequent_encroachment
        sl = fvg.bot - atr * 0.2 if direction == "BULL" else fvg.top + atr * 0.2
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        tp = entry + 2.0 * risk if direction == "BULL" else entry - 2.0 * risk
        return {
            "direction": direction,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "entry_type": "FVG_FILL",
            "rr": 2.0,
            "bias_score": bias["score"],
        }

    return {"direction": "NONE"}


# ──────────────────────────────────────────────────────────────────────────────
# New strategy (D1/H4 bias → M15 setup → M5 trigger)
# ──────────────────────────────────────────────────────────────────────────────

def new_engine_signal(d1_bars: list[Bar], h4_bars: list[Bar], m15_bars: list[Bar],
                    m5_bars: list[Bar]) -> dict:
    """Return new-engine trade decision or None."""
    if len(d1_bars) < 30 or len(h4_bars) < 30 or len(m15_bars) < 30 or len(m5_bars) < 20:
        return {"direction": "NONE"}

    bias = get_bias(d1_bars, h4_bars)
    direction = bias["direction"]
    if direction == "NEUTRAL" or bias["score"] < CFG["min_score"]:
        return {"direction": "NONE"}
    if CFG["killzone"] and not in_killzone(m15_bars[-1].time):
        return {"direction": "NONE"}
    m15_obs = find_order_blocks(m15_bars, displacement_atr_mult=1.0)
    m15_fvgs = find_fvgs(m15_bars, min_size_atr_frac=0.03)
    mark_fvg_mitigations(m15_bars, m15_fvgs)
    m15_zones = []
    for ob in m15_obs:
        if ob.mitigated or ob.side != direction:
            continue
        m15_zones.append({"side": ob.side, "top": ob.top, "bot": ob.bot,
                          "body_top": ob.body_top, "body_bot": ob.body_bot,
                          "time": ob.anchor_time, "type": "OB"})
    for fvg in m15_fvgs:
        if fvg.mitigated or fvg.side != direction:
            continue
        m15_zones.append({"side": fvg.side, "top": fvg.top, "bot": fvg.bot,
                          "ce": fvg.consequent_encroachment,
                          "time": fvg.middle_time, "type": "FVG"})
    if not m15_zones:
        return {"direction": "NONE"}

    # M5 triggers: fresh OB/FVG inside one of the M15 zones
    m5_obs = find_order_blocks(m5_bars, displacement_atr_mult=1.0)
    m5_fvgs = find_fvgs(m5_bars, min_size_atr_frac=0.03)
    mark_fvg_mitigations(m5_bars, m5_fvgs)
    fresh = 6
    atr_m5 = _atr(m5_bars, 14)

    best_trigger = None
    best_score = -1
    for zone in m15_zones:
        for ob in m5_obs:
            if ob.mitigated or ob.side != direction:
                continue
            if len(m5_bars) - 1 - ob.break_idx > fresh:
                continue
            # OB overlaps zone
            if ob.top < zone["bot"] or ob.bot > zone["top"]:
                continue
            score = (2 if zone["type"] == "OB" else 1) + (1 if ob.breaker else 0)
            if score > best_score:
                best_score = score
                best_trigger = ("M5_OB", ob)
        for fvg in m5_fvgs:
            if fvg.mitigated or fvg.side != direction:
                continue
            if len(m5_bars) - 1 - fvg.middle_idx > fresh:
                continue
            if fvg.top < zone["bot"] or fvg.bot > zone["top"]:
                continue
            score = (2 if zone["type"] == "FVG" else 1)
            if score > best_score:
                best_score = score
                best_trigger = ("M5_FVG", fvg)

    if best_trigger is None:
        return {"direction": "NONE"}

    trigger_type, trigger = best_trigger
    if trigger_type == "M5_OB":
        ob = trigger  # type: ignore[assignment]
        entry = ob.body_top if direction == "BULL" else ob.body_bot
        sl = ob.bot - atr_m5 * 0.2 if direction == "BULL" else ob.top + atr_m5 * 0.2
    else:
        fvg = trigger  # type: ignore[assignment]
        entry = fvg.consequent_encroachment
        sl = fvg.bot - atr_m5 * 0.2 if direction == "BULL" else fvg.top + atr_m5 * 0.2

    risk = abs(entry - sl)
    if risk <= 0:
        return {"direction": "NONE"}
    tp = entry + CFG["rr"] * risk if direction == "BULL" else entry - CFG["rr"] * risk

    return {
        "direction": direction,
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "entry_type": trigger_type,
        "rr": CFG["rr"],
        "bias_score": bias["score"],
        "alignment_score": bias["score"] + 10,
        "d1_zone": bias["d1_zone"],
        "h4_zone": bias["h4_zone"],
    }


# ──────────────────────────────────────────────────────────────────────────────
# Trade simulation
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class Trade:
    direction: str
    entry: float
    sl: float
    tp: float
    entry_time: datetime
    exit_time: Optional[datetime] = None
    exit_price: Optional[float] = None
    pnl_r: float = 0.0
    outcome: str = "OPEN"


def simulate_trades(bars: list[Bar], signals: list[dict], one_position: bool = True,
                    cooldown_bars: int = 0) -> list[Trade]:
    """Walk forward: a signal at bar i is assumed entered at bar i+1 open."""
    trades: list[Trade] = []
    i = 0
    busy_until = -1  # last exit index when one_position
    last_signal_i = -10**9
    while i < len(signals) - 1:
        sig = signals[i]
        i += 1
        if sig.get("direction") == "NONE":
            continue
        if i >= len(bars) - 1:
            continue
        if one_position and i < busy_until:
            continue
        if i - last_signal_i < cooldown_bars:
            continue
        last_signal_i = i
        entry_bar = bars[i]
        entry = entry_bar.open
        # Use signal SL/TP but recompute R relative to actual entry
        risk = abs(entry - sig["sl"])
        reward = abs(sig["tp"] - entry)
        atr_floor = _atr(bars[max(0, i - 20):i + 1], 14) * 0.1
        if risk <= 0 or risk < atr_floor:  # degenerate stop — skip trade
            continue
        direction = sig["direction"]
        t = Trade(direction=direction, entry=entry, sl=sig["sl"], tp=sig["tp"],
                  entry_time=entry_bar.time)
        exit_idx = min(len(bars) - 1, i + 47)
        for j in range(i, min(len(bars), i + 48)):  # max hold 48 bars
            b = bars[j]
            if direction == "BULL":
                if b.low <= t.sl:
                    t.exit_price = t.sl
                    t.exit_time = b.time
                    t.pnl_r = -1.0
                    t.outcome = "LOSS"
                    exit_idx = j
                    break
                if b.high >= t.tp:
                    t.exit_price = t.tp
                    t.exit_time = b.time
                    t.pnl_r = reward / risk
                    t.outcome = "WIN"
                    exit_idx = j
                    break
            else:
                if b.high >= t.sl:
                    t.exit_price = t.sl
                    t.exit_time = b.time
                    t.pnl_r = -1.0
                    t.outcome = "LOSS"
                    exit_idx = j
                    break
                if b.low <= t.tp:
                    t.exit_price = t.tp
                    t.exit_time = b.time
                    t.pnl_r = reward / risk
                    t.outcome = "WIN"
                    exit_idx = j
                    break
        else:
            # Time-expired: close at last bar close
            b = bars[exit_idx]
            t.exit_price = b.close
            t.exit_time = b.time
            t.pnl_r = (b.close - entry) / risk if direction == "BULL" else (entry - b.close) / risk
            t.outcome = "TIMEOUT"
        trades.append(t)
        busy_until = exit_idx + 1
        i += 1  # avoid re-entry on next bar
    return trades


def report_metrics(trades: list[Trade]) -> dict:
    if not trades:
        return {"trades": 0}
    wins = [t for t in trades if t.outcome == "WIN"]
    losses = [t for t in trades if t.outcome == "LOSS"]
    timeouts = [t for t in trades if t.outcome == "TIMEOUT"]
    win_rate = len(wins) / len(trades) if trades else 0.0
    gross_profit = sum(t.pnl_r for t in wins)
    gross_loss = abs(sum(t.pnl_r for t in losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    avg_r = sum(t.pnl_r for t in trades) / len(trades) if trades else 0.0

    # Max drawdown in R
    peak = equity = 0.0
    max_dd = 0.0
    for t in trades:
        equity += t.pnl_r
        peak = max(peak, equity)
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd

    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "timeouts": len(timeouts),
        "win_rate": round(win_rate, 3),
        "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else "inf",
        "avg_r": round(avg_r, 3),
        "max_drawdown_r": round(max_dd, 3),
        "expectancy": round(avg_r, 3),
    }


def generate_signals_for_bars(strategy, d1_bars: list[Bar], h4_bars: list[Bar],
                              m15_bars: list[Bar], m5_bars: Optional[list[Bar]] = None,
                              start_i: int = 0, stride: int = 1) -> list[dict]:
    """Walk forward, generate one signal per M15 bar (re-evaluated).

    start_i limits the walk window; stride samples every `stride`-th bar (others emit NONE).
    Signal list stays aligned with m15 bar indexes so simulate_trades bar math holds.
    """
    signals: list[dict] = []
    min_off = max(max(30, 50), start_i)
    m5_ptr = 0
    if m5_bars is not None:
        start_t = m15_bars[min_off].time
        while m5_ptr < len(m5_bars) and m5_bars[m5_ptr].time <= start_t:
            m5_ptr += 1
        m5_ptr -= 1
    for i in range(len(m15_bars)):
        if i < min_off or (i - min_off) % stride:
            signals.append({"direction": "NONE"})
            continue
        t_now = m15_bars[i].time
        d1 = bars_up_to(d1_bars, t_now, 120)
        h4 = bars_up_to(h4_bars, t_now, 500)
        m15 = m15_bars[max(0, i - 200):i + 1]
        if m5_bars is not None:
            m15_t = m15_bars[i].time
            while m5_ptr + 1 < len(m5_bars) and m5_bars[m5_ptr + 1].time <= m15_t:
                m5_ptr += 1
            m5 = m5_bars[max(0, m5_ptr - 199):m5_ptr + 1]
            if not m5 or m5[-1].time > m15_t:
                continue
            if (m15_t - m5[-1].time).total_seconds() > 900:  # stale M5 — skip
                continue
            sig = strategy(d1, h4, m15, m5)
        else:
            sig = strategy(d1, h4, m15)
        signals.append(sig)
    return signals


def generate_swing_signals(d1_bars: list[Bar], h4_bars: list[Bar]) -> list[dict]:
    """Generate one swing signal per H4 bar (windows cut at h4[i].time — no look-ahead)."""
    signals: list[dict] = []
    min_off = 50
    for i in range(min_off, len(h4_bars)):
        t_now = h4_bars[i].time
        d1 = bars_up_to(d1_bars, t_now, 120)
        h4 = h4_bars[max(0, i - 50):i + 1]
        signals.append(swing_signal(d1, h4))
    return signals


# ──────────────────────────────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────────────────────────────

def main():
    log.info("═" * 70)
    log.info("OMNI Gold Backtest: baseline vs precision engine")
    log.info("═" * 70)

    # Load real MT5 export history (falls back to yfinance proxy if missing)
    m5_raw = load_mt5_csv(DATA_DIR / "hist_XAUUSD_m5.csv", max_bars=220_000)
    m15_raw = load_mt5_csv(DATA_DIR / "hist_XAUUSD_m15.csv", max_bars=280_000)
    h1_raw = load_mt5_csv(DATA_DIR / "hist_XAUUSD_h1.csv", max_bars=70_000)
    if not m15_raw or not h1_raw:
        log.warning("MT5 CSVs missing — falling back to yfinance GC=F proxy")
        if yf is None:
            raise SystemExit("No MT5 CSVs and no yfinance installed — export MT5 history first")
        m5_raw = fetch_yf(TICKER, "5m", period="60d")
        m15_raw = fetch_yf(TICKER, "15m", period="60d")
        h1_raw = fetch_yf(TICKER, "1h", period="2y")
    h4_raw = resample_to_h4(h1_raw)
    d1_raw = resample_to_d1(h1_raw)
    w1_raw = resample_to_w1(d1_raw)

    log.info("Timeframes ready: D1=%d H4=%d M15=%d M5=%d", len(d1_raw), len(h4_raw), len(m15_raw), len(m5_raw))

    # ── Swing bucket ─────────────────────────────────────────────────────────
    log.info("\nSwing bucket (D1/H4, hold on H4 bars)...")
    swing_signals = generate_swing_signals(d1_raw, h4_raw)
    swing_baseline_signals = generate_swing_signals(d1_raw, h4_raw)
    # Baseline swing: simple D1 bias only (ignore H4 alignment)
    def baseline_swing(d1, h4):
        if len(d1) < 30 or len(h4) < 30:
            return {"direction": "NONE"}
        bias = get_bias(d1, h4)
        direction = bias["d1_trend"] if bias["d1_trend"] != "NEUTRAL" else "NONE"
        if direction == "NONE":
            return {"direction": "NONE"}
        atr = _atr(h4, 14)
        entry = h4[-1].close
        sl = entry - 1.2 * atr if direction == "BULL" else entry + 1.2 * atr
        tp = entry + 2.4 * atr if direction == "BULL" else entry - 2.4 * atr
        return {"direction": direction, "entry": entry, "sl": sl, "tp": tp, "entry_type": "D1_BIAS", "rr": 2.0, "bias_score": bias["score"]}
    swing_base_signals = [
        baseline_swing(bars_up_to(d1_raw, h4_raw[i].time, 120), h4_raw[max(0, i - 50):i + 1])
        for i in range(50, len(h4_raw))
    ]

    swing_new_trades = simulate_trades(h4_raw, swing_signals)
    swing_base_trades = simulate_trades(h4_raw, swing_base_signals)
    swing_new_metrics = report_metrics(swing_new_trades)
    swing_base_metrics = report_metrics(swing_base_trades)

    # ── Day-trade bucket ─────────────────────────────────────────────────────
    log.info("\nDay-trade bucket (M15/M5, hold on M15 bars)...")
    day_start = max(0, len(m15_raw) - DAY_WINDOW_MONTHS * 30 * 96)
    log.info("  day-bucket walk window: %d M15 bars (from %s)",
             len(m15_raw) - day_start, m15_raw[day_start].time)
    base_signals = generate_signals_for_bars(baseline_signal, d1_raw, h4_raw, m15_raw, start_i=day_start)
    new_signals = generate_signals_for_bars(new_engine_signal, d1_raw, h4_raw, m15_raw, m5_raw, start_i=day_start)
    base_trades = simulate_trades(m15_raw, base_signals)
    new_trades = simulate_trades(m15_raw, new_signals)
    base_metrics = report_metrics(base_trades)
    new_metrics = report_metrics(new_trades)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": "XAUUSD (proxy GC=F)",
        "data_summary": {
            "d1_bars": len(d1_raw),
            "h4_bars": len(h4_raw),
            "m15_bars": len(m15_raw),
            "m5_bars": len(m5_raw),
            "start": d1_raw[0].time.isoformat() if d1_raw else "",
            "end": d1_raw[-1].time.isoformat() if d1_raw else "",
        },
        "swing_bucket": {
            "baseline": swing_base_metrics,
            "new_engine": swing_new_metrics,
        },
        "day_trade_bucket": {
            "baseline": base_metrics,
            "new_engine": new_metrics,
        },
        "sample_trades": {
            "swing_baseline": [
                {"entry": t.entry, "sl": t.sl, "tp": t.tp, "outcome": t.outcome, "pnl_r": round(t.pnl_r, 2)}
                for t in swing_base_trades[:10]
            ],
            "swing_new": [
                {"entry": t.entry, "sl": t.sl, "tp": t.tp, "outcome": t.outcome, "pnl_r": round(t.pnl_r, 2)}
                for t in swing_new_trades[:10]
            ],
            "day_baseline": [
                {"entry": t.entry, "sl": t.sl, "tp": t.tp, "outcome": t.outcome, "pnl_r": round(t.pnl_r, 2)}
                for t in base_trades[:10]
            ],
            "day_new": [
                {"entry": t.entry, "sl": t.sl, "tp": t.tp, "outcome": t.outcome, "pnl_r": round(t.pnl_r, 2)}
                for t in new_trades[:10]
            ],
        },
    }

    out_path = OUTPUT_DIR / "omni_gold_backtest_report.json"
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2)

    log.info("\nSwing baseline:")
    for k, v in swing_base_metrics.items():
        log.info("  %s: %s", k, v)
    log.info("\nSwing new engine:")
    for k, v in swing_new_metrics.items():
        log.info("  %s: %s", k, v)
    log.info("\nDay-trade baseline:")
    for k, v in base_metrics.items():
        log.info("  %s: %s", k, v)
    log.info("\nDay-trade new engine:")
    for k, v in new_metrics.items():
        log.info("  %s: %s", k, v)
    log.info("\nReport written to %s", out_path)
    return report


if __name__ == "__main__":
    main()
