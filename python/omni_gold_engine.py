"""
omni_gold_engine.py — Precision ICT/SMC engine for XAUUSD M5/M15 day-trading + D1/H4 swing bias.

Builds on existing ict_precision.py and smc_engine.py without replacing them.
Provides a clean API consumed by orchestrator.py:

    analyze_xauusd(raw_data: dict) -> dict

Output dict contains:
    - bias_narrative:  daily swing bias (BULLISH/BEARISH/NEUTRAL) + key levels
    - h4_structure:    latest BOS/CHoCH events + trend
    - alignment_score: 0..100 intraday multi-timeframe alignment
    - m15_setups:      list of M15 setup zones (OB/FVG/liquidity sweep)
    - m5_triggers:     list of M5 entry triggers chained from M15 setups
    - audit:           last detected OB/FVG levels with timestamps for manual audit

All detection is deterministic and backtestable. No live-trading risk decisions here.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterable, Literal, Optional

log = logging.getLogger(__name__)

Side = Literal["BULL", "BEAR", "NEUTRAL"]


# ──────────────────────────────────────────────────────────────────────────────
# Core bar type (chronological order: index 0 = oldest)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Bar:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def range(self) -> float:
        return max(1e-12, self.high - self.low)

    @property
    def is_bull(self) -> bool:
        return self.close > self.open

    @property
    def is_bear(self) -> bool:
        return self.close < self.open

    @property
    def mid(self) -> float:
        return (self.high + self.low) * 0.5


# ──────────────────────────────────────────────────────────────────────────────
# Adapter helpers — import existing modules where useful
# ──────────────────────────────────────────────────────────────────────────────

def _parse_time(t) -> datetime:
    """Parse a timestamp from MT5/yfinance/ISO into UTC datetime."""
    if isinstance(t, datetime):
        if t.tzinfo is None:
            return t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc)
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(float(t), tz=timezone.utc)
    if isinstance(t, str):
        s = t.strip().replace("Z", "+00:00")
        # Try ISO first
        try:
            return datetime.fromisoformat(s).astimezone(timezone.utc)
        except Exception:
            pass
        for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            except Exception:
                continue
    return datetime.now(timezone.utc)


def bars_from_raw(raw: list[dict], time_key: str = "t") -> list[Bar]:
    """Convert raw candle dicts (MT5/yfinance style) to Bar list."""
    out: list[Bar] = []
    for r in raw:
        try:
            t = _parse_time(r.get(time_key, r.get("time", 0)))
            o = float(r.get("o", r.get("open", 0)))
            h = float(r.get("h", r.get("high", 0)))
            l = float(r.get("l", r.get("low", 0)))
            c = float(r.get("c", r.get("close", 0)))
            v = int(r.get("v", r.get("volume", r.get("tick_volume", 0))))
            if h >= l and all(math.isfinite(x) for x in (o, h, l, c)):
                out.append(Bar(time=t, open=o, high=h, low=l, close=c, volume=v))
        except Exception:
            continue
    return out


def bars_from_smc(smc_bars: list) -> list[Bar]:
    """Adapt smc_engine.Bar (time, open, high, low, close)."""
    out: list[Bar] = []
    for b in smc_bars:
        try:
            t = _parse_time(getattr(b, "time", 0))
            out.append(Bar(time=t, open=float(b.open), high=float(b.high),
                           low=float(b.low), close=float(b.close)))
        except Exception:
            continue
    return out


def bars_from_ict_precision(ict_bars: list) -> list[Bar]:
    """Adapt ict_precision.Bar (time, o, h, l, c, v)."""
    out: list[Bar] = []
    for b in ict_bars:
        try:
            t = _parse_time(getattr(b, "time", 0))
            out.append(Bar(time=t, open=float(b.o), high=float(b.h),
                           low=float(b.l), close=float(b.c), volume=int(b.v)))
        except Exception:
            continue
    return out


def bars_to_ohlc_lists(bars: list[Bar]) -> dict:
    return {
        "time": [b.time for b in bars],
        "open": [b.open for b in bars],
        "high": [b.high for b in bars],
        "low": [b.low for b in bars],
        "close": [b.close for b in bars],
        "volume": [b.volume for b in bars],
    }


def resample_bars(bars: list[Bar], interval: str) -> list[Bar]:
    """
    Resample a chronological list of Bars to a larger interval.
    Supported intervals: H4, D1, W1.
    """
    if len(bars) < 2:
        return bars
    out: list[Bar] = []
    current: Optional[Bar] = None
    current_key: Optional[tuple] = None
    for b in bars:
        if interval == "H4":
            key = (b.time.year, b.time.month, b.time.day, b.time.hour // 4)
        elif interval == "D1":
            key = (b.time.year, b.time.month, b.time.day)
        elif interval in ("W1", "1W"):
            # ISO week key (year may differ for edge weeks)
            key = (b.time.isocalendar().year, b.time.isocalendar().week)
        else:
            raise ValueError(f"unsupported interval: {interval}")
        if current is None or key != current_key:
            if current is not None:
                out.append(current)
            current = Bar(time=b.time, open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume)
            current_key = key
        else:
            current = Bar(
                time=max(current.time, b.time),
                open=current.open,
                high=max(current.high, b.high),
                low=min(current.low, b.low),
                close=b.close,
                volume=current.volume + b.volume,
            )
    if current is not None:
        out.append(current)
    return out


# ──────────────────────────────────────────────────────────────────────────────
# Indicator utilities
# ──────────────────────────────────────────────────────────────────────────────

def _atr(bars: list[Bar], period: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i].high, bars[i].low, bars[i - 1].close
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return 0.0
    if len(trs) < period:
        return sum(trs) / len(trs)
    result = sum(trs[:period]) / period
    for tr in trs[period:]:
        result = (result * (period - 1) + tr) / period
    return result


def _ema(values: list[float], period: int) -> list[float]:
    if len(values) < period:
        return values[:]
    k = 2.0 / (period + 1)
    out = [0.0] * len(values)
    out[period - 1] = sum(values[:period]) / period
    for i in range(period, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1 - k)
    return out


def ema_from_bars(bars: list[Bar], period: int) -> float:
    if len(bars) < period:
        return 0.0
    return _ema([b.close for b in bars], period)[-1]


def _rsma(values: list[float], period: int) -> float:
    return sum(values[-period:]) / period if len(values) >= period else 0.0


# ──────────────────────────────────────────────────────────────────────────────
# Swing / structure detection
# ──────────────────────────────────────────────────────────────────────────────

def find_swings(bars: list[Bar], lookback: int = 2) -> list[dict]:
    """Fractal pivots. Returns dict list with idx, time, price, kind."""
    out: list[dict] = []
    n = len(bars)
    if n < 2 * lookback + 1:
        return out
    for i in range(lookback, n - lookback):
        h = bars[i].high
        l = bars[i].low
        is_high = all(bars[j].high <= h for j in range(i - lookback, i + lookback + 1) if j != i)
        is_low = all(bars[j].low >= l for j in range(i - lookback, i + lookback + 1) if j != i)
        if is_high:
            out.append({"idx": i, "time": bars[i].time, "price": h, "kind": "HIGH"})
        if is_low:
            out.append({"idx": i, "time": bars[i].time, "price": l, "kind": "LOW"})
    return out


def find_structure_events(bars: list[Bar], lookback: int = 2) -> list[dict]:
    """
    Walk forward and detect BOS/CHoCH on confirmed swing structure.
    Returns list of events: {kind, direction, bar_idx, bar_time, swing_price}.
    """
    swings = find_swings(bars, lookback=lookback)
    if not swings:
        return []
    by_confirm = sorted(swings, key=lambda s: s["idx"] + lookback)
    sw_iter = iter(by_confirm)
    next_sw = next(sw_iter, None)
    active_high: Optional[dict] = None
    active_low: Optional[dict] = None
    events: list[dict] = []
    trend: Side = "NEUTRAL"

    for i, b in enumerate(bars):
        while next_sw is not None and (next_sw["idx"] + lookback) <= i:
            if next_sw["kind"] == "HIGH":
                active_high = next_sw
            else:
                active_low = next_sw
            next_sw = next(sw_iter, None)

        if active_high is not None and b.close > active_high["price"] and i > active_high["idx"]:
            kind = "BOS" if trend == "BULL" else "CHOCH"
            events.append({
                "kind": kind, "direction": "BULL",
                "bar_idx": i, "bar_time": b.time,
                "swing_price": active_high["price"],
            })
            trend = "BULL"
            active_high = None

        if active_low is not None and b.close < active_low["price"] and i > active_low["idx"]:
            kind = "BOS" if trend == "BEAR" else "CHOCH"
            events.append({
                "kind": kind, "direction": "BEAR",
                "bar_idx": i, "bar_time": b.time,
                "swing_price": active_low["price"],
            })
            trend = "BEAR"
            active_low = None

    return events


# ──────────────────────────────────────────────────────────────────────────────
# Fair Value Gaps (including inverse and consequent encroachment)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class FVG:
    side: Side
    middle_idx: int
    middle_time: datetime
    top: float
    bot: float
    size: float
    mitigated: bool = False
    inverse: bool = False

    def contains(self, price: float) -> bool:
        return self.bot <= price <= self.top

    @property
    def consequent_encroachment(self) -> float:
        return (self.top + self.bot) * 0.5


def find_fvgs(bars: list[Bar], min_size_atr_frac: float = 0.05, atr_period: int = 14) -> list[FVG]:
    """3-bar imbalance. bars[i-1], bars[i], bars[i+1]; i is the displacement candle."""
    n = len(bars)
    if n < 3:
        return []
    a = _atr(bars, atr_period)
    min_size = a * min_size_atr_frac if a > 0 else 0.0
    out: list[FVG] = []
    for i in range(1, n - 1):
        c1, c2, c3 = bars[i - 1], bars[i], bars[i + 1]
        # Bullish FVG: c1.high < c3.low
        if c1.high < c3.low:
            top, bot = c3.low, c1.high
            if top - bot >= min_size:
                out.append(FVG(side="BULL", middle_idx=i, middle_time=c2.time,
                               top=top, bot=bot, size=top - bot))
        # Bearish FVG: c1.low > c3.high
        if c1.low > c3.high:
            top, bot = c1.low, c3.high
            if top - bot >= min_size:
                out.append(FVG(side="BEAR", middle_idx=i, middle_time=c2.time,
                               top=top, bot=bot, size=top - bot))
    return out


def find_inverted_fvgs(bars: list[Bar], min_size_atr_frac: float = 0.05) -> list[FVG]:
    """
    Inverse FVG (CISD): price closes through an opposing FVG, confirming intent.
    Detected on the most recent 8 bars to avoid stale signals.
    """
    n = len(bars)
    if n < 5:
        return []
    a = _atr(bars, 14)
    min_size = a * min_size_atr_frac if a > 0 else 0.0
    out: list[FVG] = []
    for i in range(1, min(8, n - 2)):
        c1, c2, c3 = bars[n - i - 2], bars[n - i - 1], bars[n - i]
        # Bullish inverse: current close above a bearish FVG
        if c1.high < c3.low:
            top, bot = c3.low, c1.high
            if bars[-1].close > top and top - bot >= min_size:
                out.append(FVG(side="BULL", middle_idx=n - i - 1, middle_time=c2.time,
                               top=top, bot=bot, size=top - bot, inverse=True))
        # Bearish inverse: current close below a bullish FVG
        if c1.low > c3.high:
            top, bot = c1.low, c3.high
            if bars[-1].close < bot and top - bot >= min_size:
                out.append(FVG(side="BEAR", middle_idx=n - i - 1, middle_time=c2.time,
                               top=top, bot=bot, size=top - bot, inverse=True))
    return out


def mark_fvg_mitigations(bars: list[Bar], fvgs: list[FVG]) -> None:
    """Mark FVGs mitigated when price closes through the full gap."""
    for fvg in fvgs:
        for bar in bars[fvg.middle_idx + 1:]:
            if fvg.side == "BULL" and bar.close < fvg.bot:
                fvg.mitigated = True
                break
            if fvg.side == "BEAR" and bar.close > fvg.top:
                fvg.mitigated = True
                break


# ──────────────────────────────────────────────────────────────────────────────
# Order Blocks (displacement-validated, mitigated/unmitigated, breaker)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class OrderBlock:
    side: Side
    anchor_idx: int
    anchor_time: datetime
    break_idx: int
    top: float
    bot: float
    body_top: float
    body_bot: float
    mitigated: bool = False
    breaker: bool = False
    strength: str = "MEDIUM"

    def contains(self, price: float) -> bool:
        return self.bot <= price <= self.top


def find_order_blocks(bars: list[Bar], displacement_atr_mult: float = 1.5,
                      max_lookback: int = 30, atr_period: int = 14) -> list[OrderBlock]:
    """
    OB anchored at the last opposing candle before a displacement move.
    Breaker OB: when the OB itself is broken in the opposite direction after formation.
    """
    n = len(bars)
    if n < 3:
        return []
    out: list[OrderBlock] = []

    for i in range(1, n):
        b = bars[i]
        local = bars[max(0, i - atr_period):i]
        if len(local) < 2:
            continue
        a = _atr(local, atr_period)
        if a <= 0:
            continue
        threshold = a * displacement_atr_mult

        if b.is_bull and (b.close - b.open) >= threshold:
            for j in range(i - 1, max(-1, i - max_lookback), -1):
                if bars[j].is_bear:
                    out.append(OrderBlock(
                        side="BULL", anchor_idx=j, anchor_time=bars[j].time,
                        break_idx=i,
                        top=bars[j].high, bot=bars[j].low,
                        body_top=max(bars[j].open, bars[j].close),
                        body_bot=min(bars[j].open, bars[j].close),
                        strength="STRONG" if (b.close - b.open) >= threshold * 1.5 else "MEDIUM",
                    ))
                    break

        if b.is_bear and (b.open - b.close) >= threshold:
            for j in range(i - 1, max(-1, i - max_lookback), -1):
                if bars[j].is_bull:
                    out.append(OrderBlock(
                        side="BEAR", anchor_idx=j, anchor_time=bars[j].time,
                        break_idx=i,
                        top=bars[j].high, bot=bars[j].low,
                        body_top=max(bars[j].open, bars[j].close),
                        body_bot=min(bars[j].open, bars[j].close),
                        strength="STRONG" if (b.open - b.close) >= threshold * 1.5 else "MEDIUM",
                    ))
                    break

    # Mitigation: price closes through the OB body.
    for ob in out:
        for k in range(ob.break_idx + 1, n):
            if ob.side == "BULL" and bars[k].close < ob.body_bot:
                ob.mitigated = True
                break
            if ob.side == "BEAR" and bars[k].close > ob.body_top:
                ob.mitigated = True
                break

    # Breaker: after mitigation, price reclaims the OB in the opposite direction.
    for ob in out:
        if not ob.mitigated:
            continue
        for k in range(ob.break_idx + 1, n):
            if ob.side == "BULL" and bars[k].close > ob.top:
                ob.breaker = True
                ob.mitigated = False  # breaker OB becomes valid again, opposite side
                ob.side = "BEAR"
                break
            if ob.side == "BEAR" and bars[k].close < ob.bot:
                ob.breaker = True
                ob.mitigated = False
                ob.side = "BULL"
                break

    return out


# ──────────────────────────────────────────────────────────────────────────────
# Liquidity pools & sweeps
# ──────────────────────────────────────────────────────────────────────────────

def find_equal_levels(bars: list[Bar], kind: Literal["high", "low"],
                      tolerance_atr_frac: float = 0.15,
                      min_touches: int = 2, atr_period: int = 14) -> list[dict]:
    """Cluster swing highs/lows within tolerance to find EQH/EQL liquidity pools."""
    swings = find_swings(bars, lookback=2)
    points = [s for s in swings if s["kind"] == ("HIGH" if kind == "high" else "LOW")]
    if not points:
        return []
    a = _atr(bars, atr_period)
    if a <= 0:
        return []
    tol = a * tolerance_atr_frac
    points = sorted(points, key=lambda s: s["price"])
    out: list[dict] = []
    used = [False] * len(points)
    for i, p in enumerate(points):
        if used[i]:
            continue
        members = [i]
        for j in range(i + 1, len(points)):
            if used[j]:
                continue
            if abs(points[j]["price"] - p["price"]) <= tol:
                members.append(j)
        if len(members) >= min_touches:
            prices = sorted(points[m]["price"] for m in members)
            level = prices[len(prices) // 2]
            out.append({
                "level": level,
                "touches": len(members),
                "times": [points[m]["time"] for m in members],
                "kind": kind,
            })
            for m in members:
                used[m] = True
    return out


def detect_sweep(bars: list[Bar], level: float, direction: Side,
                 tolerance_atr_frac: float = 0.10) -> Optional[dict]:
    """
    Detect a liquidity sweep of `level` followed by close-back reversal.
    direction=BULL: wick below level then close back above (buy-side sweep).
    direction=BEAR: wick above level then close back below (sell-side sweep).
    """
    n = len(bars)
    if n < 3:
        return None
    a = _atr(bars, 14)
    tol = a * tolerance_atr_frac if a > 0 else level * 0.001

    for i in range(n - 1, max(0, n - 12), -1):
        b = bars[i]
        if direction == "BULL":
            if b.low < level - tol and b.close > level:
                return {"bar_idx": i, "bar_time": b.time, "level": level,
                        "wick_extreme": b.low, "direction": "BULL"}
        else:
            if b.high > level + tol and b.close < level:
                return {"bar_idx": i, "bar_time": b.time, "level": level,
                        "wick_extreme": b.high, "direction": "BEAR"}
    return None


def find_recent_sweeps(bars: list[Bar], levels: list[dict], direction: Side) -> list[dict]:
    """Run detect_sweep over a list of liquidity levels."""
    out: list[dict] = []
    for lvl in levels:
        sweep = detect_sweep(bars, lvl["level"], direction)
        if sweep:
            sweep["pool"] = lvl
            out.append(sweep)
    return out


# ──────────────────────────────────────────────────────────────────────────────
# Premium / Discount (dealing range equilibrium)
# ──────────────────────────────────────────────────────────────────────────────

def dealing_range_stats(bars: list[Bar]) -> dict:
    """Return high, low, mid (equilibrium), and discount/premium zones."""
    if not bars:
        return {"high": 0.0, "low": 0.0, "equilibrium": 0.0,
                "premium": [], "discount": [], "range": 0.0}
    high = max(b.high for b in bars)
    low = min(b.low for b in bars)
    rng = high - low
    eq = (high + low) * 0.5
    return {
        "high": high, "low": low, "equilibrium": eq,
        "premium": [eq + rng * 0.25, high],
        "discount": [low, eq - rng * 0.25],
        "range": rng,
    }


def price_zone(bars: list[Bar], price: Optional[float] = None) -> str:
    """Return whether price is in premium, discount, or equilibrium zone."""
    if not bars:
        return "UNKNOWN"
    price = price or bars[-1].close
    stats = dealing_range_stats(bars)
    if price >= stats["equilibrium"]:
        if price >= stats["premium"][0]:
            return "PREMIUM"
        return "EQUILIBRIUM_UPPER"
    else:
        if price <= stats["discount"][1]:
            return "DISCOUNT"
        return "EQUILIBRIUM_LOWER"


# ──────────────────────────────────────────────────────────────────────────────
# Killzone timing
# ──────────────────────────────────────────────────────────────────────────────

def killzone_state(dt: Optional[datetime] = None) -> dict:
    """Return current killzone info for London/NY/Silver Bullet windows."""
    dt = dt or datetime.now(timezone.utc)
    h, wd = dt.hour, dt.weekday()
    active = ""
    windows = []
    if 7 <= h < 10:
        active = "LONDON_OPEN"
        windows.append("LONDON")
    if 10 <= h < 14:
        active = "LONDON_NY_OVERLAP"
        windows.extend(["LONDON", "NY"])
    if 12 <= h < 15:
        windows.append("NY_OPEN")
    if 13 <= h < 17:
        active = "SILVER_BULLET"
        windows.append("SILVER_BULLET")
    if 19 <= h < 21:
        windows.append("NY_CLOSE")
    # ICT killzones are most active Tue-Thu
    quality = 1.0 if wd in (1, 2, 3) else 0.7
    return {
        "active": active,
        "windows": list(set(windows)),
        "in_killzone": bool(windows),
        "quality": quality,
        "weekday_quality": quality,
    }


def session_label(dt: datetime) -> str:
    h = dt.hour
    if h >= 22 or h < 7:
        return "ASIA"
    if 7 <= h < 12:
        return "LONDON"
    if 12 <= h < 17:
        return "NEW_YORK"
    if 17 <= h < 22:
        return "NY_CLOSE"
    return "OFF_HOURS"


# ──────────────────────────────────────────────────────────────────────────────
# AMD model (Accumulation-Manipulation-Distribution)
# ──────────────────────────────────────────────────────────────────────────────

def detect_amd_phase(m15_bars: list[Bar]) -> dict:
    """
    Classify current ICT AMD phase from M15 bars using session ranges.
    Returns phase, direction, Asia range, sweep info.
    """
    if not m15_bars:
        return {"phase": "UNKNOWN", "direction": "", "asia_high": 0.0, "asia_low": 0.0}

    # Use last 24h of M15 bars (96 bars)
    bars = m15_bars[-96:] if len(m15_bars) > 96 else m15_bars[:]
    now = bars[-1].time
    asia_bars = [b for b in bars if (b.time.hour >= 22 or b.time.hour < 7)]
    london_bars = [b for b in bars if 7 <= b.time.hour < 10]
    ny_bars = [b for b in bars if 10 <= b.time.hour < 14]

    phase = "OFF_HOURS"
    direction = ""
    asia_high = max((b.high for b in asia_bars), default=0.0)
    asia_low = min((b.low for b in asia_bars), default=0.0)

    if 22 <= now.hour or now.hour < 7:
        phase = "ACCUMULATION"
    elif 7 <= now.hour < 10:
        phase = "MANIPULATION"
        # Determine manipulation direction from London sweep
        if london_bars:
            b = max(london_bars, key=lambda x: x.high)
            if b.high > asia_high and b.close < asia_high:
                direction = "SELL"
            elif b.low < asia_low and b.close > asia_low:
                direction = "BUY"
    elif 10 <= now.hour < 14:
        phase = "DISTRIBUTION"
        if ny_bars:
            first_ny = ny_bars[0]
            if first_ny.close > asia_high:
                direction = "BUY"
            elif first_ny.close < asia_low:
                direction = "SELL"
    elif 14 <= now.hour < 17:
        phase = "LATE_DIST"

    return {
        "phase": phase,
        "direction": direction,
        "asia_high": asia_high,
        "asia_low": asia_low,
    }


# ──────────────────────────────────────────────────────────────────────────────
# Bias engine: D1/H4 swing bias
# ──────────────────────────────────────────────────────────────────────────────

def compute_swing_bias(d1_bars: list[Bar], h4_bars: list[Bar],
                       weekly_bars: Optional[list[Bar]] = None) -> dict:
    """
    Compute swing bias from D1/H4/weekly structure.
    Returns bias dict with direction, score, key levels, narrative.
    """
    d1_structure = find_structure_events(d1_bars, lookback=2)
    h4_structure = find_structure_events(h4_bars, lookback=2)

    d1_trend = "NEUTRAL"
    if d1_structure:
        last = d1_structure[-1]
        d1_trend = last["direction"]

    h4_trend = "NEUTRAL"
    if h4_structure:
        last = h4_structure[-1]
        h4_trend = last["direction"]

    d1_range = dealing_range_stats(d1_bars[-30:] if len(d1_bars) > 30 else d1_bars)
    h4_range = dealing_range_stats(h4_bars[-50:] if len(h4_bars) > 50 else h4_bars)

    d1_zone = price_zone(d1_bars[-30:] if len(d1_bars) > 30 else d1_bars)
    h4_zone = price_zone(h4_bars[-50:] if len(h4_bars) > 50 else h4_bars)

    # Sweep detection on D1/H4 highs/lows
    d1_highs = find_equal_levels(d1_bars, "high")
    d1_lows = find_equal_levels(d1_bars, "low")
    h4_highs = find_equal_levels(h4_bars, "high")
    h4_lows = find_equal_levels(h4_bars, "low")

    d1_high_sweeps = find_recent_sweeps(d1_bars[-20:], d1_highs, "BEAR")
    d1_low_sweeps = find_recent_sweeps(d1_bars[-20:], d1_lows, "BULL")
    h4_high_sweeps = find_recent_sweeps(h4_bars[-30:], h4_highs, "BEAR")
    h4_low_sweeps = find_recent_sweeps(h4_bars[-30:], h4_lows, "BULL")

    # Weekly context
    weekly_bias = "NEUTRAL"
    if weekly_bars and len(weekly_bars) >= 4:
        w_recent = weekly_bars[-4:]
        if w_recent[-1].close > w_recent[0].close:
            weekly_bias = "BULL"
        elif w_recent[-1].close < w_recent[0].close:
            weekly_bias = "BEAR"

    # Alignment scoring
    score = 50
    reasons = []
    if d1_trend == h4_trend and d1_trend != "NEUTRAL":
        score += 25
        reasons.append(f"D1/H4 aligned {d1_trend}")
    elif d1_trend != "NEUTRAL" and h4_trend != "NEUTRAL":
        score -= 15
        reasons.append(f"D1 {d1_trend} vs H4 {h4_trend} conflict")
    else:
        reasons.append("One timeframe neutral")

    if weekly_bias == d1_trend and weekly_bias != "NEUTRAL":
        score += 15
        reasons.append(f"Weekly {weekly_bias} aligned")

    if d1_zone in ("PREMIUM",) and d1_trend == "BEAR":
        score += 10
        reasons.append("D1 price in premium — bearish bias reinforced")
    elif d1_zone in ("DISCOUNT",) and d1_trend == "BULL":
        score += 10
        reasons.append("D1 price in discount — bullish bias reinforced")

    if h4_zone in ("PREMIUM",) and h4_trend == "BEAR":
        score += 8
        reasons.append("H4 price in premium — bearish delivery zone")
    elif h4_zone in ("DISCOUNT",) and h4_trend == "BULL":
        score += 8
        reasons.append("H4 price in discount — bullish delivery zone")

    if d1_high_sweeps and h4_trend == "BEAR":
        score += 10
        reasons.append("D1 high liquidity swept + H4 bearish")
    if d1_low_sweeps and h4_trend == "BULL":
        score += 10
        reasons.append("D1 low liquidity swept + H4 bullish")

    score = max(0, min(100, score))

    if score >= 70:
        bias = d1_trend if d1_trend != "NEUTRAL" else h4_trend
    elif score <= 30:
        bias = "BEAR" if (d1_trend == "BULL" or h4_trend == "BULL") else "BULL"
    else:
        bias = "NEUTRAL"

    narrative = (
        f"{bias}: D1={d1_trend} ({d1_zone}) | H4={h4_trend} ({h4_zone}) | "
        f"Weekly={weekly_bias} | score={score}/100. "
        f"Key levels: D1 EQ={d1_range['equilibrium']:.2f} H4 EQ={h4_range['equilibrium']:.2f}; "
        f"recent sweeps: D1H={len(d1_high_sweeps)} D1L={len(d1_low_sweeps)} H4H={len(h4_high_sweeps)} H4L={len(h4_low_sweeps)}."
    )

    return {
        "direction": bias,
        "score": score,
        "d1_trend": d1_trend,
        "h4_trend": h4_trend,
        "weekly_bias": weekly_bias,
        "d1_zone": d1_zone,
        "h4_zone": h4_zone,
        "d1_range": d1_range,
        "h4_range": h4_range,
        "d1_high_sweeps": len(d1_high_sweeps),
        "d1_low_sweeps": len(d1_low_sweeps),
        "h4_high_sweeps": len(h4_high_sweeps),
        "h4_low_sweeps": len(h4_low_sweeps),
        "narrative": narrative,
        "reasons": reasons,
        "d1_structure_events": d1_structure[-3:] if d1_structure else [],
        "h4_structure_events": h4_structure[-3:] if h4_structure else [],
    }


def serialize_event(ev: dict) -> dict:
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in ev.items()}


# ──────────────────────────────────────────────────────────────────────────────
# M15 setup zone detection
# ──────────────────────────────────────────────────────────────────────────────

def find_m15_setups(m15_bars: list[Bar], bias: dict) -> list[dict]:
    """
    Find M15 setup zones: unmitigated OB/FVG aligned with D1/H4 bias,
    plus liquidity sweep + structure shift confirmation.
    """
    setups: list[dict] = []
    if len(m15_bars) < 20:
        return setups

    obs = find_order_blocks(m15_bars, displacement_atr_mult=1.2)
    fvgs = find_fvgs(m15_bars, min_size_atr_frac=0.05)
    mark_fvg_mitigations(m15_bars, fvgs)
    inv_fvgs = find_inverted_fvgs(m15_bars)
    structure = find_structure_events(m15_bars, lookback=2)
    highs = find_equal_levels(m15_bars, "high")
    lows = find_equal_levels(m15_bars, "low")

    price = m15_bars[-1].close
    bias_dir = bias.get("direction", "NEUTRAL")

    # OB setups
    for ob in obs:
        if ob.mitigated:
            continue
        if bias_dir != "NEUTRAL" and ob.side != bias_dir:
            continue
        dist = abs(price - ob.body_top) / _atr(m15_bars, 14)
        if dist > 2.0:
            continue
        struct_aligned = any(
            e["direction"] == ob.side and e["bar_idx"] >= ob.break_idx
            for e in structure[-5:]
        )
        setups.append({
            "type": "OB_BREAKER" if ob.breaker else "OB_MITIGATION",
            "side": ob.side,
            "level_top": round(ob.top, 3),
            "level_bot": round(ob.bot, 3),
            "body_top": round(ob.body_top, 3),
            "body_bot": round(ob.body_bot, 3),
            "anchor_time": ob.anchor_time.isoformat(),
            "strength": ob.strength,
            "mitigated": ob.mitigated,
            "struct_aligned": struct_aligned,
            "distance_atr": round(dist, 2),
        })

    # FVG setups
    for fvg in fvgs + inv_fvgs:
        if fvg.mitigated:
            continue
        if bias_dir != "NEUTRAL" and fvg.side != bias_dir:
            continue
        if not fvg.contains(price):
            continue
        setups.append({
            "type": "FVG_INVERSE" if fvg.inverse else "FVG_FILL",
            "side": fvg.side,
            "level_top": round(fvg.top, 3),
            "level_bot": round(fvg.bot, 3),
            "consequent_encroachment": round(fvg.consequent_encroachment, 3),
            "middle_time": fvg.middle_time.isoformat(),
            "size_atr_frac": round(fvg.size / _atr(m15_bars, 14), 2),
            "mitigated": fvg.mitigated,
        })

    # Liquidity sweep setups
    for lvl in (highs if bias_dir == "BEAR" else lows):
        sweep = detect_sweep(m15_bars[-20:], lvl["level"], "BEAR" if bias_dir == "BEAR" else "BULL")
        if sweep:
            setups.append({
                "type": "LIQUIDITY_SWEEP",
                "side": bias_dir,
                "level": round(lvl["level"], 3),
                "wick_extreme": round(sweep["wick_extreme"], 3),
                "sweep_time": sweep["bar_time"].isoformat(),
                "touches": lvl.get("touches", 2),
            })

    # Sort by recency/time
    return sorted(setups, key=lambda s: s.get("anchor_time", s.get("middle_time", s.get("sweep_time", ""))), reverse=True)[:8]


# ──────────────────────────────────────────────────────────────────────────────
# M5 entry trigger detection chained from M15 setups
# ──────────────────────────────────────────────────────────────────────────────

def find_m5_triggers(m5_bars: list[Bar], m15_setups: list[dict]) -> list[dict]:
    """
    For each M15 setup zone, look for M5 OB/FVG tap + structure shift
    (MSS / CHoCH) that acts as precision entry trigger.
    """
    triggers: list[dict] = []
    if len(m5_bars) < 20 or not m15_setups:
        return triggers

    m5_obs = find_order_blocks(m5_bars, displacement_atr_mult=1.0)
    m5_fvgs = find_fvgs(m5_bars, min_size_atr_frac=0.03)
    mark_fvg_mitigations(m5_bars, m5_fvgs)
    m5_structure = find_structure_events(m5_bars, lookback=1)
    price = m5_bars[-1].close

    for setup in m15_setups:
        side = setup.get("side", "NEUTRAL")
        if side == "NEUTRAL":
            continue

        # Zone from M15 setup
        if "level_top" in setup and "level_bot" in setup:
            zone_top = setup["level_top"]
            zone_bot = setup["level_bot"]
        elif "level" in setup:
            zone_top = setup["level"] + _atr(m5_bars, 14) * 0.5
            zone_bot = setup["level"] - _atr(m5_bars, 14) * 0.5
        else:
            continue

        # Look for M5 OB inside zone
        for ob in m5_obs:
            if ob.mitigated or ob.side != side:
                continue
            if ob.top < zone_bot or ob.bot > zone_top:
                continue
            # Recent structure shift after OB formation
            struct = [e for e in m5_structure if e["direction"] == side and e["bar_idx"] >= ob.break_idx]
            if not struct:
                continue
            triggers.append({
                "m15_setup_type": setup["type"],
                "trigger_type": "M5_OB_TAP",
                "side": side,
                "entry_zone_top": round(ob.top, 3),
                "entry_zone_bot": round(ob.bot, 3),
                "anchor_time": ob.anchor_time.isoformat(),
                "structure_shift_time": struct[-1]["bar_time"].isoformat(),
                "current_price": round(price, 3),
                "in_zone": ob.contains(price),
            })

        # Look for M5 FVG inside zone
        for fvg in m5_fvgs:
            if fvg.mitigated or fvg.side != side:
                continue
            if fvg.top < zone_bot or fvg.bot > zone_top:
                continue
            struct = [e for e in m5_structure if e["direction"] == side and e["bar_idx"] >= fvg.middle_idx]
            if not struct:
                continue
            triggers.append({
                "m15_setup_type": setup["type"],
                "trigger_type": "M5_FVG_TAP",
                "side": side,
                "entry_zone_top": round(fvg.top, 3),
                "entry_zone_bot": round(fvg.bot, 3),
                "consequent_encroachment": round(fvg.consequent_encroachment, 3),
                "middle_time": fvg.middle_time.isoformat(),
                "structure_shift_time": struct[-1]["bar_time"].isoformat(),
                "current_price": round(price, 3),
                "in_zone": fvg.contains(price),
            })

    return sorted(triggers, key=lambda t: t.get("anchor_time", t.get("middle_time", "")), reverse=True)[:8]


# ──────────────────────────────────────────────────────────────────────────────
# Audit helpers
# ──────────────────────────────────────────────────────────────────────────────

def audit_last_sessions(bars: list[Bar], timeframe: str, n_sessions: int = 5) -> list[dict]:
    """
    For the last N trading sessions, report OBs and FVGs with timestamps/levels.
    A 'session' is defined by UTC date.
    """
    if not bars:
        return []
    sessions: dict[str, list[Bar]] = {}
    for b in bars:
        d = b.time.strftime("%Y-%m-%d")
        sessions.setdefault(d, []).append(b)

    dates = sorted(sessions.keys())[-n_sessions:]
    audit: list[dict] = []
    for d in dates:
        sbars = sessions[d]
        obs = find_order_blocks(sbars, displacement_atr_mult=1.0)
        fvgs = find_fvgs(sbars, min_size_atr_frac=0.03)
        mark_fvg_mitigations(sbars, fvgs)
        audit.append({
            "date": d,
            "timeframe": timeframe,
            "bars": len(sbars),
            "order_blocks": [
                {
                    "side": ob.side,
                    "top": round(ob.top, 3),
                    "bot": round(ob.bot, 3),
                    "body_top": round(ob.body_top, 3),
                    "body_bot": round(ob.body_bot, 3),
                    "anchor_time": ob.anchor_time.isoformat(),
                    "mitigated": ob.mitigated,
                    "breaker": ob.breaker,
                    "strength": ob.strength,
                }
                for ob in obs
            ],
            "fvgs": [
                {
                    "side": fvg.side,
                    "top": round(fvg.top, 3),
                    "bot": round(fvg.bot, 3),
                    "consequent_encroachment": round(fvg.consequent_encroachment, 3),
                    "middle_time": fvg.middle_time.isoformat(),
                    "mitigated": fvg.mitigated,
                }
                for fvg in fvgs
            ],
        })
    return audit


# ──────────────────────────────────────────────────────────────────────────────
# Top-level API
# ──────────────────────────────────────────────────────────────────────────────

def analyze_xauusd(raw_data: dict) -> dict:
    """
    Main entry point. raw_data is the MT5 omni_data.json shape with charts.
    Returns dict with bias_narrative, h4_structure, alignment_score, setups, triggers, audit.
    """
    charts = raw_data.get("charts", {})
    xau = charts.get("XAUUSD", {})

    # Support multiple bar formats
    d1_raw = xau.get("D1", xau.get("d1", []))
    h4_raw = xau.get("H4", xau.get("h4", []))
    m15_raw = xau.get("M15", xau.get("m15", []))
    m5_raw = xau.get("M5", xau.get("m5", []))
    w1_raw = xau.get("W1", xau.get("w1", []))

    d1 = bars_from_raw(d1_raw)
    h4 = bars_from_raw(h4_raw)
    m15 = bars_from_raw(m15_raw)
    m5 = bars_from_raw(m5_raw)
    w1 = bars_from_raw(w1_raw)

    bias = compute_swing_bias(d1, h4, w1)
    m15_setups = find_m15_setups(m15, bias)
    m5_triggers = find_m5_triggers(m5, m15_setups)
    amd = detect_amd_phase(m15)
    kz = killzone_state()

    # Alignment score combines bias score, killzone, amd, and trigger quality
    alignment = bias["score"]
    if kz["in_killzone"]:
        alignment += 5
    if amd["phase"] in ("DISTRIBUTION", "LATE_DIST") and amd["direction"] == bias["direction"]:
        alignment += 10
    if m5_triggers:
        alignment += 10
    alignment = max(0, min(100, alignment))

    m15_audit = audit_last_sessions(m15, "M15", n_sessions=5)
    m5_audit = audit_last_sessions(m5, "M5", n_sessions=5)

    return {
        "symbol": "XAUUSD",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "bias_narrative": bias["narrative"],
        "swing_bias": {
            "direction": bias["direction"],
            "score": bias["score"],
            "alignment_score": alignment,
            "d1_trend": bias["d1_trend"],
            "h4_trend": bias["h4_trend"],
            "weekly_bias": bias["weekly_bias"],
            "d1_zone": bias["d1_zone"],
            "h4_zone": bias["h4_zone"],
            "d1_equilibrium": round(bias["d1_range"]["equilibrium"], 3),
            "h4_equilibrium": round(bias["h4_range"]["equilibrium"], 3),
            "d1_high": round(bias["d1_range"]["high"], 3),
            "d1_low": round(bias["d1_range"]["low"], 3),
            "h4_high": round(bias["h4_range"]["high"], 3),
            "h4_low": round(bias["h4_range"]["low"], 3),
            "reasons": bias["reasons"],
        },
        "h4_structure": {
            "trend": bias["h4_trend"],
            "latest_events": [serialize_event(e) for e in bias["h4_structure_events"][-3:]],
        },
        "intraday_context": {
            "amd_phase": amd["phase"],
            "amd_direction": amd["direction"],
            "asia_high": round(amd["asia_high"], 3),
            "asia_low": round(amd["asia_low"], 3),
            "killzone": kz,
        },
        "m15_setups": m15_setups,
        "m5_triggers": m5_triggers,
        "audit": {
            "M15": m15_audit,
            "M5": m5_audit,
        },
    }


def _self_test() -> None:
    """Synthetic fixture to validate engine functions."""
    from smc_engine import _make_fixture
    bars = bars_from_smc(_make_fixture())
    bias = compute_swing_bias(bars, bars)
    print("[OK] self-test bias:", bias["direction"], "score", bias["score"])
    print("[OK] narrative:", bias["narrative"][:120])
    obs = find_order_blocks(bars)
    fvgs = find_fvgs(bars)
    print(f"[OK] OBs={len(obs)} FVGs={len(fvgs)} swings={len(find_swings(bars))}")


if __name__ == "__main__":
    _self_test()
