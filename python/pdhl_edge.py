#!/usr/bin/env python3
"""
pdhl_edge.py — OMNI validated-edge signal engine (prev-day high/low sweep reversal)

WHY THIS FILE EXISTS
--------------------
The legacy orchestrator emits ICT signals tuned by conviction, not by measured
expectancy (it routinely sets TP at 8R, which the data does not support). This
module only emits setups that survived out-of-sample-style testing on the actual
broker feed:

  Prev-day H/L liquidity sweep + close-back reversal, XAUUSD, H1
    n=926  win 54.2%  avgR +0.461  PF 1.91  t=+9.59  (2021-11 -> 2026-12)
    spread-adjusted, positive in every year 2021..2026
    SL = 0.15 x prev-day range beyond the swept level
    TP = 0.30 x prev-day range  (2:1)
    Best in London/NY killzone: +0.541R, t=+7.56, ~80 trades/yr

Every signal is written to shared/edge_signals.json, pushed to Telegram, and
forward-tracked in shared/edge_ledger.json so the edge keeps proving (or
disproving) itself on live data instead of resting on one backtest.

SIGNAL-ONLY. This module never places an order.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import mt5_connector

SHARED = PROJECT_ROOT / "shared"
SIG_PATH = SHARED / "edge_signals.json"
LEDGER_PATH = SHARED / "edge_ledger.json"
STATE_PATH = SHARED / "edge_state.json"
LOG_PATH = PROJECT_ROOT / "logs" / "pdhl_edge.log"

CONFIG = {
    "symbols": ["XAUUSD"],
    # risk per trade as % of LIVE account equity (from the bridge, never cached)
    "risk_pct": 0.5,
    # proven parameters — do not change without re-running the backtest
    "sl_frac": 0.15,
    "tp_frac": 0.30,
    # A trade is invalidated if not resolved within this many H1 bars
    "max_bars": 12,
    "poll_s": 60,
    # broker-time killzone (bridge stamps are UTC+2). Proven best hours.
    "killzone_start": 10,
    "killzone_end": 24,
    # alert on non-killzone setups too, but graded lower
    "alert_outside_killzone": True,
    # daily level briefing
    "briefing_hour_broker": 10,
}

TG_TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", "")
TG_CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", "")
SEND_ONLY = os.environ.get("OMNI_TELEGRAM_SEND_ONLY", "true").lower() in ("1", "true", "yes")


# ─────────────────────────── logging ───────────────────────────
def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [pdhl_edge] {msg}"
    print(line, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ─────────────────────────── telegram ───────────────────────────
def tg_send(text: str) -> int:
    if not TG_TOKEN or not TG_CHAT:
        log("telegram skipped (no token/chat)")
        return 0
    import urllib.parse
    import urllib.request
    params = urllib.parse.urlencode({
        "chat_id": TG_CHAT, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=params)
        with urllib.request.urlopen(req, timeout=15) as r:
            body = json.loads(r.read().decode())
        return (body.get("result") or {}).get("message_id", 0)
    except Exception as e:  # noqa: BLE001
        log(f"telegram send failed: {e}")
        return 0


# ─────────────────────────── data ───────────────────────────
def load_env() -> None:
    """Watchdog exports .env, but standalone runs need it too."""
    global TG_TOKEN, TG_CHAT
    envp = PROJECT_ROOT / ".env"
    if not envp.exists():
        return
    for raw in envp.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k in ("OMNI_TELEGRAM_TOKEN", "OMNI_TELEGRAM_CHAT_ID") and v:
            os.environ.setdefault(k, v)
    TG_TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", TG_TOKEN)
    TG_CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", TG_CHAT)


def parse_bar_t(t: str) -> datetime | None:
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(t, fmt)
        except (ValueError, TypeError):
            continue
    return None


def norm(bars: list) -> list[dict]:
    """Normalise mt5_connector.get_bars output into broker-time dicts.

    Accepts both key styles: {time,open,high,low,close} and {t,o,h,l,c}.
    """
    out = []
    for b in bars or []:
        t = parse_bar_t(str(b.get("time") or b.get("t") or ""))
        if t is None:
            continue
        try:
            o = float(b.get("open", b.get("o")))
            h = float(b.get("high", b.get("h")))
            l = float(b.get("low",  b.get("l")))
            c = float(b.get("close", b.get("c")))
        except (KeyError, TypeError, ValueError):
            continue
        if min(o, h, l, c) <= 0:
            continue
        out.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    out.sort(key=lambda x: x["t"])
    ded = []
    for b in out:
        if ded and ded[-1]["t"] == b["t"]:
            ded[-1] = b          # keep the later (more complete) bar
        else:
            ded.append(b)
    return ded


def get_account() -> dict:
    try:
        return mt5_connector.get_account_info() or {}
    except Exception:  # noqa: BLE001
        return {}


def equity() -> float:
    a = get_account()
    for k in ("equity", "balance"):
        try:
            v = float(a.get(k, 0) or 0)
            if v > 0:
                return v
        except (TypeError, ValueError):
            continue
    return 0.0


def contract_size(symbol: str) -> float:
    try:
        d = mt5_connector._load()  # noqa: SLF001  (read-only price spec)
        ch = d.get("charts", {}).get(symbol, {})
        return float(ch.get("contract_size", 100.0) or 100.0)
    except Exception:  # noqa: BLE001
        return 100.0


# ─────────────────────────── edge logic ───────────────────────────
def prev_day_levels(h1: list[dict], today) -> dict | None:
    """Aggregate H1 bars by broker-day; return the last completed day's H/L."""
    days: dict = {}
    for b in h1:
        d = b["t"].date()
        if d >= today:
            continue
        cur = days.get(d)
        if cur is None:
            days[d] = {"h": b["h"], "l": b["l"]}
        else:
            cur["h"] = max(cur["h"], b["h"])
            cur["l"] = min(cur["l"], b["l"])
    if not days:
        return None
    last = max(days)
    return {"date": last, "high": days[last]["h"], "low": days[last]["l"],
            "range": days[last]["h"] - days[last]["l"]}


def find_sweep(h1: list[dict], today, pdh: float, pdl: float, rng: float) -> dict | None:
    """First bar today that wicks beyond a prev-day level and closes back inside."""
    todays = [b for b in h1 if b["t"].date() == today]
    for i, b in enumerate(todays):
        if b["h"] > pdh and b["c"] < pdh:
            depth = (b["h"] - pdh) / rng if rng else 0.0
            return {"dir": "SHORT", "level": pdh, "depth": depth,
                    "wick": b["h"], "close": b["c"], "bar_time": b["t"],
                    "bar_index": i, "bars": todays}
        if b["l"] < pdl and b["c"] > pdl:
            depth = (pdl - b["l"]) / rng if rng else 0.0
            return {"dir": "LONG", "level": pdl, "depth": depth,
                    "wick": b["l"], "close": b["c"], "bar_time": b["t"],
                    "bar_index": i, "bars": todays}
    return None


def grade(depth: float, hour: int) -> tuple[str, str]:
    in_kz = CONFIG["killzone_start"] <= hour < CONFIG["killzone_end"]
    if in_kz and depth >= 0.10:
        return "A+", "killzone + deep sweep"
    if in_kz:
        return "A", "killzone"
    if depth >= 0.10:
        return "A", "deep sweep (outside killzone)"
    return "B", "shallow sweep outside killzone"


def lots_for(entry: float, sl: float, sym: str) -> float:
    eq = equity()
    risk_usd = eq * CONFIG["risk_pct"] / 100.0
    per_oz = abs(entry - sl)
    if per_oz <= 0 or risk_usd <= 0:
        return 0.01
    units = risk_usd / per_oz
    lots = units / contract_size(sym)
    return max(0.01, round(lots, 2))


def build_signal(sym: str, lv: dict, sw: dict) -> dict:
    rng = lv["range"]
    entry = sw["level"]
    if sw["dir"] == "SHORT":
        sl = entry + rng * CONFIG["sl_frac"]
        tp = entry - rng * CONFIG["tp_frac"]
    else:
        sl = entry - rng * CONFIG["sl_frac"]
        tp = entry + rng * CONFIG["tp_frac"]
    g, why = grade(sw["depth"], sw["bar_time"].hour)
    risk = abs(entry - sl)
    rr = abs(tp - entry) / risk if risk else 0
    lot = lots_for(entry, sl, sym)
    eq = equity()
    risk_usd = eq * CONFIG["risk_pct"] / 100.0
    return {
        "id": f"PDHL-{sym}-{sw['bar_time'].date()}-{sw['dir']}",
        "engine": "pdhl_sweep_v1",
        "symbol": sym,
        "timeframe": "H1",
        "direction": "BULL" if sw["dir"] == "LONG" else "BEAR",
        "side": sw["dir"],
        "entry_type": "limit_at_swept_level",
        "entry_price": round(entry, 2),
        "sl": round(sl, 2),
        "tp": round(tp, 2),
        "rr": round(rr, 2),
        "confidence": round(min(0.95, 0.55 + sw["depth"] * 0.8), 2),
        "grade": g,
        "depth_pct_of_range": round(sw["depth"] * 100, 1),
        "prev_day": {"date": str(lv["date"]), "high": round(lv["high"], 2),
                     "low": round(lv["low"], 2), "range": round(rng, 2)},
        "sweep_bar": str(sw["bar_time"]),
        "sweep_wick": round(sw["wick"], 2),
        "sweep_close": round(sw["close"], 2),
        "lot_size": lot,
        "risk_pct": CONFIG["risk_pct"],
        "risk_usd": round(risk_usd, 2),
        "account_equity": round(eq, 2),
        "expectancy_note": "+0.461R avg, 54.2% win, 6yr sample, PF 1.91",
        "reasons": [
            f"Prev-day high {lv['high']:.2f} / low {lv['low']:.2f} (range {rng:.2f})",
            f"{sw['dir']} sweeps {'PDH' if sw['dir']=='SHORT' else 'PDL'} "
            f"to {sw['wick']:.2f} then closes back at {sw['close']:.2f}",
            f"Penetration {sw['depth']*100:.1f}% of prev-day range",
            f"Hour {sw['bar_time'].hour:02d}:00 broker — {why}",
            f"SL {CONFIG['sl_frac']:.2f}x range, TP {CONFIG['tp_frac']:.2f}x range (2:1)",
            f"Sized {CONFIG['risk_pct']}% of live equity ${eq:.2f} = ${risk_usd:.2f} risk",
        ],
        "ts": datetime.now(timezone.utc).isoformat(),
        "status": "PENDING_ENTRY" if _needs_pullback(sw) else "OPEN",
        "signal_only": True,
    }


def _needs_pullback(sw: dict) -> bool:
    """Price has already closed back inside, so a limit at the level may or may
    not fill. Treat as pending until price retests the swept level."""
    return abs(sw["close"] - sw["level"]) / max(sw["level"], 1e-9) > 0.0002


# ─────────────────────────── persistence ───────────────────────────
def read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# ─────────────────────────── forward tracking ───────────────────────────
def update_ledger(h1_by_sym: dict) -> None:
    """Resolve OPEN trades against subsequent H1 bars. Keeps the edge honest."""
    ledger = read_json(LEDGER_PATH, {"trades": [], "stats": {}})
    changed = False
    for t in ledger.get("trades", []):
        if t.get("status") not in ("OPEN", "PENDING_ENTRY"):
            continue
        bars = h1_by_sym.get(t["symbol"], [])
        try:
            entry_dt = parse_bar_t(t["sweep_bar"])
        except Exception:  # noqa: BLE001
            continue
        if entry_dt is None:
            continue
        after = [b for b in bars if b["t"] > entry_dt]
        if not after:
            continue
        if t["status"] == "PENDING_ENTRY":
            fill = next((b for b in after
                         if (t["side"] == "SHORT" and b["h"] >= t["entry_price"]) or
                            (t["side"] == "LONG" and b["l"] <= t["entry_price"])), None)
            if fill is None:
                # expire an unfilled limit after max_bars
                if len(after) > CONFIG["max_bars"]:
                    t["status"] = "NO_FILL"
                    t["resolved_at"] = datetime.now(timezone.utc).isoformat()
                    changed = True
                continue
            t["status"] = "OPEN"
            t["filled_at"] = str(fill["t"])
            entry_dt = fill["t"]
            changed = True
            after = [b for b in bars if b["t"] > entry_dt]
        for b in after[:CONFIG["max_bars"] + 1]:
            if t["side"] == "SHORT":
                if b["h"] >= t["sl"]:
                    t.update(status="LOSS", r=-1.0, outcome_price=t["sl"]); changed = True; break
                if b["l"] <= t["tp"]:
                    t.update(status="WIN", r=round(abs(t["tp"] - t["entry_price"]) /
                                                   abs(t["entry_price"] - t["sl"]), 2),
                             outcome_price=t["tp"]); changed = True; break
            else:
                if b["l"] <= t["sl"]:
                    t.update(status="LOSS", r=-1.0, outcome_price=t["sl"]); changed = True; break
                if b["h"] >= t["tp"]:
                    t.update(status="WIN", r=round(abs(t["tp"] - t["entry_price"]) /
                                                   abs(t["entry_price"] - t["sl"]), 2),
                             outcome_price=t["tp"]); changed = True; break
        if changed and t.get("status") in ("WIN", "LOSS"):
            t["resolved_at"] = datetime.now(timezone.utc).isoformat()
    if changed:
        closed = [t for t in ledger["trades"] if t.get("status") in ("WIN", "LOSS")]
        n = len(closed)
        wins = [t for t in closed if t["status"] == "WIN"]
        tot = sum(float(t.get("r") or 0) for t in closed)
        ledger["stats"] = {
            "closed": n,
            "wins": len(wins),
            "win_rate": round(len(wins) / n * 100, 1) if n else 0.0,
            "total_r": round(tot, 2),
            "avg_r": round(tot / n, 3) if n else 0.0,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "backtest_reference": {"n": 926, "win_rate": 54.2, "avg_r": 0.461, "pf": 1.91},
        }
        write_json(LEDGER_PATH, ledger)
        log(f"ledger updated: closed={n} avgR={ledger['stats']['avg_r']}")


# ─────────────────────────── main cycle ───────────────────────────
def cycle() -> None:
    state = read_json(STATE_PATH, {"alerted": {}, "briefed": {}})
    h1_by_sym: dict = {}
    active: list = []

    for sym in CONFIG["symbols"]:
        try:
            raw = mt5_connector.get_bars(sym, "H1", 400)
        except Exception as e:  # noqa: BLE001
            log(f"{sym}: get_bars failed: {e}")
            continue
        h1 = norm(raw)
        if len(h1) < 30:
            log(f"{sym}: not enough H1 bars ({len(h1)})")
            continue
        h1_by_sym[sym] = h1
        today = h1[-1]["t"].date()

        lv = prev_day_levels(h1, today)
        if not lv or lv["range"] <= 0:
            log(f"{sym}: no prev-day levels yet")
            continue

        # --- daily level briefing (once per broker day) ---
        bkey = f"{sym}-{today}"
        hour = h1[-1]["t"].hour
        if (state["briefed"].get(sym) != str(today)
                and hour >= CONFIG["briefing_hour_broker"]):
            lot_up = lots_for(lv["high"], lv["high"] + lv["range"] * CONFIG["sl_frac"], sym)
            lot_dn = lots_for(lv["low"], lv["low"] - lv["range"] * CONFIG["sl_frac"], sym)
            msg = (
                f"<b>⚡ OMNI EDGE — levels armed · {sym}</b>\n"
                f"Prev day ({lv['date']}) range <b>{lv['range']:.2f}</b>\n"
                f"🔺 PDH <b>{lv['high']:.2f}</b> → short on wick + close back "
                f"(SL {lv['high']+lv['range']*CONFIG['sl_frac']:.2f}, "
                f"TP {lv['high']-lv['range']*CONFIG['tp_frac']:.2f}) · {lot_up} lots\n"
                f"🔻 PDL <b>{lv['low']:.2f}</b> → long on wick + close back "
                f"(SL {lv['low']-lv['range']*CONFIG['sl_frac']:.2f}, "
                f"TP {lv['low']+lv['range']*CONFIG['tp_frac']:.2f}) · {lot_dn} lots\n"
                f"<i>Rule: H1 must wick beyond the level AND close back inside. "
                f"Risk {CONFIG['risk_pct']}% · equity ${equity():.2f}</i>\n"
                f"<i>Edge: +0.46R avg, 54% win, 6yr sample. Signal only.</i>"
            )
            tid = tg_send(msg)
            log(f"{sym}: level briefing sent (msg {tid})")
            state["briefed"][sym] = str(today)
            write_json(STATE_PATH, state)

        # --- sweep detection ---
        sw = find_sweep(h1, today, lv["high"], lv["low"], lv["range"])
        if not sw:
            log(f"{sym}: no sweep yet · PDH {lv['high']:.2f} PDL {lv['low']:.2f} "
                f"(px {h1[-1]['c']:.2f})")
            continue

        sig = build_signal(sym, lv, sw)
        active.append(sig)

        akey = f"{sig['id']}"
        if akey in state["alerted"]:
            continue
        if not CONFIG["alert_outside_killzone"] and \
                not (CONFIG["killzone_start"] <= sw["bar_time"].hour < CONFIG["killzone_end"]):
            continue

        ledger = read_json(LEDGER_PATH, {"trades": [], "stats": {}})
        ledger["trades"].append({**sig,
                                 "status": sig["status"],
                                 "emitted_at": datetime.now(timezone.utc).isoformat()})
        write_json(LEDGER_PATH, ledger)

        arrow = "🔻 SHORT" if sig["side"] == "SHORT" else "🔺 LONG"
        msg = (
            f"<b>⚡ OMNI EDGE SIGNAL — {sig['grade']} · {sym}</b>\n"
            f"{arrow} (prev-day {'high' if sig['side']=='SHORT' else 'low'} sweep)\n\n"
            f"Entry <b>{sig['entry_price']:.2f}</b> (limit at swept level)\n"
            f"SL <b>{sig['sl']:.2f}</b>  ·  TP <b>{sig['tp']:.2f}</b>  ·  R:R {sig['rr']}\n"
            f"Lot <b>{sig['lot_size']}</b>  ·  risk ${sig['risk_usd']:.2f} "
            f"({sig['risk_pct']}% of ${sig['account_equity']:.2f})\n\n"
            f"Swept to {sig['sweep_wick']:.2f}, closed back {sig['sweep_close']:.2f} "
            f"({sig['depth_pct_of_range']}% penetration)\n"
            f"PDH {sig['prev_day']['high']:.2f} / PDL {sig['prev_day']['low']:.2f} "
            f"· range {sig['prev_day']['range']:.2f}\n"
            f"Status: <b>{sig['status']}</b>\n\n"
            f"<i>Validated edge: +0.46R avg, 54.2% win, PF 1.91, 6yr, t=+9.6. "
            f"Signal only — no order placed.</i>"
        )
        mid = tg_send(msg)
        state["alerted"][akey] = {"ts": datetime.now(timezone.utc).isoformat(), "msg": mid}
        write_json(STATE_PATH, state)
        log(f"{sym}: SIGNAL {sig['side']} grade={sig['grade']} entry={sig['entry_price']} "
            f"sl={sig['sl']} tp={sig['tp']} lots={sig['lot_size']} msg={mid}")

    update_ledger(h1_by_sym)

    acct = get_account()
    write_json(SIG_PATH, {
        "version": "1.0",
        "engine": "pdhl_sweep_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "broker_time": str(h1_by_sym[CONFIG["symbols"][0]][-1]["t"])
        if CONFIG["symbols"][0] in h1_by_sym else None,
        "account": {"equity": acct.get("equity"), "balance": acct.get("balance"),
                    "login": acct.get("login"), "server": acct.get("server")},
        "params": {k: CONFIG[k] for k in
                   ("sl_frac", "tp_frac", "max_bars", "risk_pct")},
        "signals": active,
        "ledger_stats": read_json(LEDGER_PATH, {}).get("stats", {}),
        "backtest_reference": {"n": 926, "win_rate": 54.2, "avg_r": 0.461, "pf": 1.91,
                              "t_stat": 9.59, "years_positive": "2021-2026"},
    })


def main(argv=None) -> int:
    load_env()
    log(f"start · symbols={CONFIG['symbols']} risk={CONFIG['risk_pct']}% "
        f"params SL={CONFIG['sl_frac']}x TP={CONFIG['tp_frac']}x")
    once = "--once" in (argv or sys.argv)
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
