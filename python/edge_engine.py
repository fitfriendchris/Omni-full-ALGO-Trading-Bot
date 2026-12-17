#!/usr/bin/env python3
"""
edge_engine.py — OMNI live signal engine, driven only by measured results.

WHAT IS VALIDATED AND WHAT IS NOT (measured on this broker's own bars)
----------------------------------------------------------------------
VALIDATED (positive, broad parameter plateau, most years positive):
  Gold D1 time-series momentum.
    lookback 60d, hold 5d, long-only, ATR(14) 2.0x stop
    n=276, win 58.2%, t=+3.49, CAGR +5.4%, maxDD 6.7%, Sharpe 1.18, 6/8 yrs+
    Broad plateau: positive for lookbacks 30-180d and holds 3-20d.
    Caveat: it is a low-drawdown TIMING filter, not a return monster. At 1%
    risk it returns ~5.4%/yr vs 14.4% for simply holding gold, with a fifth of
    the drawdown. Most of the profit came from 2025.

NOT VALIDATED (tested and failed — do not trade as signals):
  Prev-day high/low liquidity sweep reversal (the "ICT sweep"):
    2:1 version -0.100R, t=-2.47. 1:1 version +0.005R, t=+0.18 = exactly zero.
    Resolved on M15 so fill order was observed, not assumed. This falsifies the
    earlier +0.46R claim, which came from optimistic intrabar TP-before-SL
    ordering. The levels are still published below as CONTEXT because traders
    watch them, but they carry no measured edge.
  Fair value gap retrace, NY range breakout, EMA50 pullback, D1 5/10/20d
  momentum, breakout continuation: all negative.

So this engine emits ONE validated signal (momentum regime) plus the prev-day
levels as clearly-labelled context. Signal-only: it never places an order.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import mt5_connector
import pdhl_edge as P  # reused for bar normalisation / prev-day levels

SHARED = PROJECT_ROOT / "shared"
SIG_PATH = SHARED / "edge_signals.json"
LEDGER_PATH = SHARED / "edge_ledger.json"
STATE_PATH = SHARED / "edge_state.json"
LOG_PATH = PROJECT_ROOT / "logs" / "edge_engine.log"

CONFIG = {
    "symbols": ["XAUUSD"],
    "risk_pct": 1.0,
    # validated momentum parameters
    "lookback_d": 60,
    "hold_d": 5,
    "sl_atr_mult": 2.0,
    "atr_len": 14,
    "long_only": True,
    "poll_s": 300,
    # prev-day levels are context only
    "publish_levels": True,
    "briefing_hour_broker": 10,
}

TG_TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", "")
TG_CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", "")

MOM_STATS = ("n=276 win 58.2% t=+3.49 CAGR +5.4% maxDD 6.7% Sharpe 1.18 6/8yrs")


def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [edge] {msg}"
    print(line, flush=True)
    # When stdout is redirected to logs/edge_engine.log by the supervisor, the
    # print above already persisted the line. Only append ourselves when run
    # interactively, otherwise every line lands twice.
    if not sys.stdout.isatty():
        return
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_env() -> None:
    global TG_TOKEN, TG_CHAT
    p = PROJECT_ROOT / ".env"
    if p.exists():
        for raw in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in ("OMNI_TELEGRAM_TOKEN", "OMNI_TELEGRAM_CHAT_ID") and v:
                os.environ.setdefault(k, v)
    TG_TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", TG_TOKEN)
    TG_CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", TG_CHAT)


def tg_send(text: str) -> int:
    if not TG_TOKEN or not TG_CHAT:
        log("telegram skipped (no creds)")
        return 0
    import urllib.parse
    import urllib.request
    body = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text,
                                   "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=body)
        with urllib.request.urlopen(req, timeout=15) as r:
            return (json.loads(r.read().decode()).get("result") or {}).get("message_id", 0)
    except Exception as e:  # noqa: BLE001
        log(f"telegram failed: {e}")
        return 0


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, p)


def atr(bars: list[dict], i: int, n: int = 14) -> float:
    trs = []
    for j in range(max(1, i - n + 1), i + 1):
        h, l, pc = bars[j]["h"], bars[j]["l"], bars[j - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def equity() -> float:
    try:
        a = mt5_connector.get_account_info() or {}
        for k in ("equity", "balance"):
            v = float(a.get(k, 0) or 0)
            if v > 0:
                return v
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def account() -> dict:
    try:
        return mt5_connector.get_account_info() or {}
    except Exception:  # noqa: BLE001
        return {}


def contract_size(sym: str) -> float:
    try:
        d = mt5_connector._load()  # noqa: SLF001
        return float(d.get("charts", {}).get(sym, {}).get("contract_size", 100.0) or 100.0)
    except Exception:  # noqa: BLE001
        return 100.0


def momentum_state(d1: list[dict]) -> dict | None:
    """Where are we in the 60d momentum / 5d hold cycle?"""
    lb, hold = CONFIG["lookback_d"], CONFIG["hold_d"]
    if len(d1) < lb + 2:
        return None
    i = len(d1) - 1                     # latest closed-ish bar
    past = d1[i]["c"] - d1[i - lb]["c"]
    pos = 1 if past > 0 else -1
    if CONFIG["long_only"] and pos < 0:
        pos = 0
    a = atr(d1, i, CONFIG["atr_len"])
    entry = d1[i]["c"]
    stop = entry - CONFIG["sl_atr_mult"] * a if pos > 0 else \
        (entry + CONFIG["sl_atr_mult"] * a if pos < 0 else entry)
    # days since the momentum sign last flipped, to know rebalance phase
    flip = None
    for j in range(i, lb, -1):
        s = 1 if (d1[j]["c"] - d1[j - lb]["c"]) > 0 else -1
        if s != (1 if past > 0 else -1):
            flip = j
            break
    phase = (i - flip) % hold if flip is not None else 0
    return {"pos": pos, "past_move": past, "atr": a, "entry": entry, "stop": stop,
            "days_since_flip": (i - flip) if flip is not None else None,
            "cycle_day": phase, "bar_date": str(d1[i]["t"])[:10]}


def emit_momentum(sym: str, st: dict, d1: list[dict]) -> dict | None:
    if st["pos"] == 0:
        return None
    a = st["atr"]
    if a <= 0:
        return None
    eq = equity()
    risk_usd = eq * CONFIG["risk_pct"] / 100.0
    risk_pts = abs(st["entry"] - st["stop"])
    if risk_pts <= 0:
        return None
    lots = max(0.01, round((risk_usd / risk_pts) / contract_size(sym), 2))
    side = "LONG" if st["pos"] > 0 else "SHORT"
    return {
        "id": f"MOM-{sym}-{st['bar_date']}-{side}",
        "engine": "momentum_d1_v1",
        "symbol": sym,
        "timeframe": "D1",
        "direction": "BULL" if st["pos"] > 0 else "BEAR",
        "side": side,
        "entry_type": "market_at_close",
        "entry_price": round(st["entry"], 2),
        "sl": round(st["stop"], 2),
        "tp": None,
        "exit_rule": f"time exit after {CONFIG['hold_d']} days, or {CONFIG['sl_atr_mult']}x ATR stop",
        "hold_days": CONFIG["hold_d"],
        "lookback_d": CONFIG["lookback_d"],
        "momentum_pts": round(st["past_move"], 2),
        "atr": round(a, 2),
        "grade": "VALIDATED",
        "lot_size": lots,
        "risk_pct": CONFIG["risk_pct"],
        "risk_usd": round(risk_usd, 2),
        "account_equity": round(eq, 2),
        "phase_note": f"cycle day {st['cycle_day']+1}/{CONFIG['hold_d']}",
        "expectancy_note": MOM_STATS,
        "validated": True,
        "reasons": [
            f"{CONFIG['lookback_d']}d momentum {st['past_move']:+.2f} pts "
            f"({'up' if st['past_move']>0 else 'down'})",
            f"ATR({CONFIG['atr_len']}) {a:.2f} -> stop {CONFIG['sl_atr_mult']}x = {risk_pts:.2f} pts",
            f"Risk {CONFIG['risk_pct']}% of live equity ${eq:.2f} = ${risk_usd:.2f}",
            f"Rebalance every {CONFIG['hold_d']} days (currently day "
            f"{st['cycle_day']+1})",
        ],
        "ts": datetime.now(timezone.utc).isoformat(),
        "status": "OPEN",
        "signal_only": True,
    }


def levels_context(sym: str, h1: list[dict]) -> dict | None:
    if not CONFIG["publish_levels"] or not h1:
        return None
    today = h1[-1]["t"].date()
    lv = P.prev_day_levels(h1, today)
    if not lv:
        return None
    rng = lv["range"]
    return {
        "symbol": sym,
        "prev_day": str(lv["date"]),
        "pdh": round(lv["high"], 2),
        "pdl": round(lv["low"], 2),
        "range": round(rng, 2),
        "sh_sl": round(lv["high"] + rng * .15, 2),
        "sh_tp": round(lv["high"] - rng * .30, 2),
        "lg_sl": round(lv["low"] - rng * .15, 2),
        "lg_tp": round(lv["low"] + rng * .30, 2),
        "edge_status": "NO MEASURED EDGE (-0.100R @2:1, +0.005R @1:1, M15-resolved)",
        "note": "Levels for context only. Do not trade these as a system.",
    }


def update_ledger(d1_by_sym: dict, h1_by_sym: dict) -> None:
    """Resolve momentum trades by time exit, so the edge is checked forward."""
    led = read_json(LEDGER_PATH, {"trades": [], "stats": {}})
    changed = False
    hold = CONFIG["hold_d"]
    for t in led.get("trades", []):
        if t.get("status") != "OPEN":
            continue
        bars = d1_by_sym.get(t["symbol"])
        if not bars:
            continue
        idx = next((k for k, b in enumerate(bars)
                    if str(b["t"])[:10] == t.get("entry_date")), None)
        if idx is None or len(bars) - 1 - idx < hold:
            # still running: mark to market
            cur = bars[-1]["c"]
            mv = (cur - t["entry_price"]) if t["side"] == "LONG" else (t["entry_price"] - cur)
            t["unrealised_r"] = round(mv / abs(t["entry_price"] - t["sl"]), 2) \
                if t["entry_price"] != t["sl"] else 0.0
            continue
        exit_px = bars[idx + hold]["c"]
        stopped = False
        for j in range(idx + 1, min(idx + hold + 1, len(bars))):
            if t["side"] == "LONG" and bars[j]["l"] <= t["sl"]:
                exit_px, stopped = t["sl"], True
                break
            if t["side"] == "SHORT" and bars[j]["h"] >= t["sl"]:
                exit_px, stopped = t["sl"], True
                break
        mv = (exit_px - t["entry_price"]) if t["side"] == "LONG" \
            else (t["entry_price"] - exit_px)
        r = mv / abs(t["entry_price"] - t["sl"]) if t["entry_price"] != t["sl"] else 0
        t.update(status="WIN" if r > 0 else "LOSS", r=round(r, 2),
                 exit_price=round(exit_px, 2), stopped_out=stopped,
                 resolved_at=datetime.now(timezone.utc).isoformat())
        changed = True
    if changed:
        closed = [t for t in led["trades"] if t.get("status") in ("WIN", "LOSS")]
        n = len(closed)
        wins = sum(1 for t in closed if t["status"] == "WIN")
        tot = sum(float(t.get("r") or 0) for t in closed)
        led["stats"] = {
            "closed": n, "wins": wins,
            "win_rate": round(wins / n * 100, 1) if n else 0.0,
            "total_r": round(tot, 2),
            "avg_r": round(tot / n, 3) if n else 0.0,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "backtest_reference": {"n": 276, "win_rate": 58.2, "t": 3.49,
                                   "cagr": 5.4, "maxdd": 6.7},
        }
        write_json(LEDGER_PATH, led)
        log(f"ledger: {n} closed, avgR {led['stats']['avg_r']}")


def cycle() -> None:
    state = read_json(STATE_PATH, {"alerted": {}, "briefed": {}})
    d1_by, h1_by = {}, {}
    signals, contexts = [], []

    for sym in CONFIG["symbols"]:
        try:
            d1 = P.norm(mt5_connector.get_bars(sym, "D1", 2000))
            h1 = P.norm(mt5_connector.get_bars(sym, "H1", 500))
        except Exception as e:  # noqa: BLE001
            log(f"{sym}: bars failed: {e}")
            continue
        if len(d1) < CONFIG["lookback_d"] + 3:
            log(f"{sym}: insufficient D1 ({len(d1)})")
            continue
        d1_by[sym], h1_by[sym] = d1, h1

        st = momentum_state(d1)
        if not st:
            continue
        sig = emit_momentum(sym, st, d1)
        if sig:
            sig["entry_date"] = st["bar_date"]
            signals.append(sig)

            key = sig["id"]
            if key not in state["alerted"]:
                led = read_json(LEDGER_PATH, {"trades": [], "stats": {}})
                led["trades"].append({**sig, "status": "OPEN",
                                      "emitted_at": datetime.now(timezone.utc).isoformat()})
                write_json(LEDGER_PATH, led)

                arrow = "🟢 LONG" if sig["side"] == "LONG" else "🔴 SHORT"
                msg = (
                    f"<b>⚡ OMNI VALIDATED SIGNAL — {sym} D1</b>\n"
                    f"{arrow} momentum regime ({sig['lookback_d']}d)\n\n"
                    f"Entry <b>{sig['entry_price']:.2f}</b> (market at close)\n"
                    f"Stop <b>{sig['sl']:.2f}</b> ({sig['atr']:.2f} ATR x "
                    f"{CONFIG['sl_atr_mult']})\n"
                    f"Exit: time exit in {sig['hold_days']} days or stop\n"
                    f"Lot <b>{sig['lot_size']}</b> · risk ${sig['risk_usd']:.2f} "
                    f"({sig['risk_pct']}% of ${sig['account_equity']:.2f})\n"
                    f"Cycle: {sig['phase_note']}\n\n"
                    f"<i>Backtest: {MOM_STATS}. Signal only, no order placed.</i>"
                )
                mid = tg_send(msg)
                state["alerted"][key] = {"ts": datetime.now(timezone.utc).isoformat(),
                                         "msg": mid}
                write_json(STATE_PATH, state)
                log(f"{sym}: SIGNAL {sig['side']} entry={sig['entry_price']} "
                    f"sl={sig['sl']} lots={sig['lot_size']} msg={mid}")

        ctx = levels_context(sym, h1)
        if ctx:
            contexts.append(ctx)

        # daily briefing at broker hour >= 10, once per day
        today = str(d1[-1]["t"])[:10]
        hour = h1[-1]["t"].hour if h1 else 0
        if state["briefed"].get(sym) != today and hour >= CONFIG["briefing_hour_broker"]:
            bias = ("LONG" if st["past_move"] > 0 else "SHORT") if st["pos"] != 0 \
                else ("LONG bias, standing aside" if st["past_move"] > 0 else "SHORT bias")
            stance = ("TRADE LONG — momentum regime is up"
                      if st["pos"] > 0 else
                      "STAND ASIDE — momentum down, and the short leg has no edge")
            msg = (
                f"<b>📊 OMNI GOLD BRIEF — {today}</b>\n\n"
                f"<b>Bias: {bias}</b>\n"
                f"<b>Stance: {stance}</b>\n"
                f"  {CONFIG['lookback_d']}d momentum {st['past_move']:+.1f} pts · "
                f"ATR {st['atr']:.1f}\n"
                f"  Equity ${equity():.2f}\n"
            )
            if ctx:
                msg += (
                    f"\n<b>Levels (context only — no measured edge)</b>\n"
                    f"  PDH <b>{ctx['pdh']:.2f}</b>  PDL <b>{ctx['pdl']:.2f}</b>  "
                    f"range {ctx['range']:.2f}\n"
                    f"  Sweep-reversal tested: -0.10R @2:1, +0.005R @1:1 on M15 fills\n"
                )
            msg += ("\n<i>SMC/ICT sweeps, FVGs, order blocks, session breakouts all "
                    "tested negative on this feed. Only momentum has positive "
                    "expectancy.</i>")
            tid = tg_send(msg)
            state["briefed"][sym] = today
            write_json(STATE_PATH, state)
            log(f"{sym}: brief sent msg={tid}")

    update_ledger(d1_by, h1_by)

    acct = account()
    write_json(SIG_PATH, {
        "version": "2.0",
        "engine": "momentum_d1_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "account": {"equity": acct.get("equity"), "balance": acct.get("balance"),
                    "login": acct.get("login"), "server": acct.get("server")},
        "params": {k: CONFIG[k] for k in ("lookback_d", "hold_d", "sl_atr_mult",
                                          "risk_pct", "long_only")},
        "signals": signals,
        "levels_context": contexts,
        "ledger_stats": read_json(LEDGER_PATH, {}).get("stats", {}),
        "validation": {
            "momentum": {"n": 276, "win_rate": 58.2, "t": 3.49, "cagr": 5.4,
                         "maxdd": 6.7, "sharpe": 1.18, "years_positive": "6/8",
                         "plateau": "lookbacks 30-180d, holds 3-20d all positive"},
            "rejected": {
                "pdhl_sweep_2to1": {"avg_r": -0.100, "t": -2.47},
                "pdhl_sweep_1to1": {"avg_r": 0.005, "t": 0.18},
                "fvg_retrace": {"avg_r": -1.244, "t": -12.44},
                "ny_range_breakout": {"avg_r": -0.700, "t": -3.97},
                "ema50_pullback": {"avg_r": -0.053, "t": -2.54},
                "breakout_continuation": {"avg_r": -0.298, "t": -8.21},
            },
        },
    })


def main() -> int:
    load_env()
    log(f"start syms={CONFIG['symbols']} lb={CONFIG['lookback_d']}d "
        f"hold={CONFIG['hold_d']}d risk={CONFIG['risk_pct']}%")
    once = "--once" in sys.argv
    while True:
        try:
            cycle()
        except Exception:  # noqa: BLE001
            log("cycle error:\n" + traceback.format_exc())
        if once:
            return 0
        time.sleep(CONFIG["poll_s"])


if __name__ == "__main__":
    sys.exit(main())
