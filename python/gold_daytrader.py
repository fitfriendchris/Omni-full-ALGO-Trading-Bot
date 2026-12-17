#!/usr/bin/env python3
"""
gold_daytrader.py — live day-trade signals for XAUUSD, from a validated rule set.

WHAT WAS VALIDATED (see docs/GOLD_DAYTRADING_PLAYBOOK.md for the full trail)
---------------------------------------------------------------------------
Rules:
  H1 EMA200 trend filter  ->  M15 55-bar channel breakout, WITH the trend
  Initial stop 2.5 x ATR(14)   Trailing stop 3.0 x ATR (ratchets, never loosens)
  Hard time cap 24h (96 M15 bars)   LONG ONLY

Protocol: parameters chosen on 2022-09..2024-12 by train t-stat ONLY, then
validated on 2025-01..2026-12 which was never used to select.

  TRAIN   n=311  win 41.5%  avgR +0.246  PF 1.59  t=+2.78
  TEST    n=280  win 38.2%  avgR +0.105  PF 1.23  t=+1.32
  1% risk compounding 2022-2026: +170.7% total, max drawdown -15.4%
  Yearly R: 2022 +10.0  2023 +31.5  2024 +35.0  2025 +14.9  2026 +14.3
  Longest losing streak: 12 trades.
  Spread sensitivity: +0.086R at 0.53 spread, breakeven near 1.15.

HONEST LIMITS
  * Test-window t=1.32 is BELOW the usual 1.96 threshold. Directionally
    validated, not statistically certain. Forward ledger is the real proof.
  * Win rate is ~38%, and a 12-loss streak is normal. This is a trend system;
    it pays on the few runners.
  * Shorts tested weak (t=+0.97) and are excluded.
  * Edge dies if gold spread > ~1.1 points. Do not run on a wide-spread account.

Signal-only. It never places an order.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import mt5_connector  # noqa: E402
import pdhl_edge as P  # noqa: E402
from gold_daytrade_robust import htf_map, state_at, resolve_trailing  # noqa: E402

SHARED = ROOT / "shared"
SIG = SHARED / "daytrade_signals.json"
LEDGER = SHARED / "daytrade_ledger.json"
STATE = SHARED / "daytrade_state.json"
LOG = ROOT / "logs" / "gold_daytrader.log"

CFG = {
    "symbol": "XAUUSD",
    "channel": 55,
    "atr_mult": 2.5,
    "trail_mult": 3.0,
    "max_bars": 96,
    "ema_len": 200,
    "risk_pct": 1.0,
    "poll_s": 300,
    "long_only": True,
    "scan_bars": 4,        # how many recent closed M15 bars to scan for fills
    "spread": 0.58,        # live XAUUSD spread: bridge ask-bid = 0.58 (verified)
}

TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", "")
CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", "")


def log(m):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [daytrader] {m}"
    print(line, flush=True)


def load_env():
    global TOKEN, CHAT
    p = ROOT / ".env"
    if p.exists():
        for raw in p.read_text(errors="ignore").splitlines():
            if "=" in raw and not raw.strip().startswith("#"):
                k, _, v = raw.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", TOKEN)
    CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", CHAT)


def tg(text):
    if not TOKEN or not CHAT:
        return 0
    import urllib.parse
    import urllib.request
    body = urllib.parse.urlencode({"chat_id": CHAT, "text": text,
                                   "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage", data=body)
        with urllib.request.urlopen(req, timeout=15) as r:
            return (json.loads(r.read().decode()).get("result") or {}).get("message_id", 0)
    except Exception as e:  # noqa: BLE001
        log(f"telegram failed: {e}")
        return 0


def rj(p, d):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return d


def wj(p, o):
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_text(json.dumps(o, indent=2, default=str))
    os.replace(t, p)


def atr_at(bars, i, n=14):
    trs = []
    for j in range(max(1, i - n + 1), i + 1):
        pc = bars[j - 1]["c"]
        trs.append(max(bars[j]["h"] - bars[j]["l"],
                       abs(bars[j]["h"] - pc), abs(bars[j]["l"] - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def contract(sym):
    try:
        d = mt5_connector._load()  # noqa: SLF001
        return float((d.get("charts", {}).get(sym, {}) or {}).get("contract_size", 100) or 100)
    except Exception:  # noqa: BLE001
        return 100.0


def equity():
    try:
        a = mt5_connector.get_account_info() or {}
        return float(a.get("equity") or a.get("balance") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def find_setups(m15, h1):
    """Scan the most recent closed bars for a trend-aligned channel breakout."""
    n, mb, el = CFG["channel"], CFG["max_bars"], CFG["ema_len"]
    if len(m15) < n + mb + 5:
        return [], 0
    times, states = htf_map(h1, el)
    out = []
    start = max(n + 1, len(m15) - CFG["scan_bars"] - 1)
    for i in range(start, len(m15) - 1):
        a = atr_at(m15, i)
        if a <= 0:
            continue
        w = m15[i - n:i]
        hi = max(b["h"] for b in w)
        lo = min(b["l"] for b in w)
        tr_state = state_at(times, states, m15[i]["t"])
        b = m15[i]
        side = 0
        if tr_state > 0 and b["c"] > hi:
            side = 1
        elif tr_state < 0 and b["c"] < lo and not CFG["long_only"]:
            side = -1
        if not side:
            continue
        out.append({"i": i, "side": side, "entry": b["c"], "atr": a,
                    "sl": b["c"] - side * CFG["atr_mult"] * a,
                    "bar_time": b["t"], "channel_hi": hi, "channel_lo": lo,
                    "trend": "up" if tr_state > 0 else "down"})
    return out, state_at(times, states, m15[-1]["t"])


def update_ledger(m15):
    led = rj(LEDGER, {"trades": [], "stats": {}})
    changed = False
    for t in led["trades"]:
        if t.get("status") != "OPEN":
            continue
        idx = t.get("bar_index")
        if idx is None:
            continue
        r = resolve_trailing(m15, idx, t["side"], t["entry"], t["sl"], t["atr"],
                             CFG["trail_mult"], CFG["max_bars"])
        if r is None:
            continue
        bars_since = len(m15) - 1 - idx
        # only close the ledger row once the 24h cap has actually elapsed
        if bars_since < CFG["max_bars"]:
            t["unrealised_r"] = round(r, 2)
            changed = True
            continue
        risk = abs(t["entry"] - t["sl"])
        net = r - CFG["spread"] / risk if risk > 0 else r
        t.update(status="WIN" if net > 0 else "LOSS", r=round(net, 3),
                 resolved_at=datetime.now(timezone.utc).isoformat())
        changed = True
    if changed:
        closed = [t for t in led["trades"] if t.get("status") in ("WIN", "LOSS")]
        if closed:
            n = len(closed)
            w = sum(1 for t in closed if t["status"] == "WIN")
            tot = sum(t.get("r") or 0 for t in closed)
            led["stats"] = {"closed": n, "wins": w,
                            "win_rate": round(w / n * 100, 1),
                            "avg_r": round(tot / n, 3),
                            "total_r": round(tot, 2),
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                            "backtest": {"train_avgR": 0.246, "test_avgR": 0.105,
                                         "test_t": 1.32, "maxdd_pct": -15.4}}
        wj(LEDGER, led)


def cycle():
    st = rj(STATE, {"alerted": {}})
    m15 = P.norm(mt5_connector.get_bars(CFG["symbol"], "M15", 3000))
    h1 = P.norm(mt5_connector.get_bars(CFG["symbol"], "H1", 3000))
    if len(m15) < CFG["channel"] + 20 or len(h1) < CFG["ema_len"] + 10:
        log(f"insufficient bars m15={len(m15)} h1={len(h1)}")
        return

    setups, trend = find_setups(m15, h1)
    eq = equity()
    cs = contract(CFG["symbol"])
    emitted = []

    for s in setups:
        key = f"{s['side']}-{str(s['bar_time'])[:16]}"
        if key in st["alerted"]:
            continue
        risk_pts = abs(s["entry"] - s["sl"])
        if risk_pts <= 0:
            continue
        risk_usd = eq * CFG["risk_pct"] / 100
        lots = max(0.01, round((risk_usd / risk_pts) / cs, 2))
        sig = {
            "id": key, "engine": "gold_daytrader_v1",
            "symbol": CFG["symbol"], "side": "LONG" if s["side"] > 0 else "SHORT",
            "direction": s["side"], "timeframe": "M15/H1",
            "entry_price": round(s["entry"], 2), "sl": round(s["sl"], 2),
            "tp": None,
            "stop_rule": f"initial {CFG['atr_mult']}x ATR, then trail "
                         f"{CFG['trail_mult']}x ATR behind the highest high",
            "time_cap": "24h (96 M15 bars)",
            "atr": round(s["atr"], 2),
            "channel": f"{CFG['channel']}-bar channel",
            "htf_trend": f"H1 EMA{CFG['ema_len']} = {s['trend']}",
            "lot_size": lots, "risk_pct": CFG["risk_pct"],
            "risk_usd": round(risk_usd, 2), "equity": round(eq, 2),
            "grade": "VALIDATED (train-selected, out-of-sample positive)",
            "stats_note": "train t=+2.78 n=311 | test +0.105R t=+1.32 n=280 | "
                          "maxDD -15.4% | wins 38%",
            "warning": "38% win rate and 12-trade losing streaks are normal. "
                       "Most profit comes from a few trend runners.",
            "validated": True, "signal_only": True,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "bar_time": str(s["bar_time"]), "bar_index": s["i"],
            "entry_date": str(s["bar_time"])[:10],
        }
        led = rj(LEDGER, {"trades": [], "stats": {}})
        led["trades"].append({**sig, "status": "OPEN"})
        wj(LEDGER, led)

        msg = (
            f"<b>⚡ GOLD DAY TRADE — {sig['symbol']}</b>\n"
            f"<b>{sig['side']}</b> @ <b>{sig['entry_price']:.2f}</b>\n\n"
            f"Stop <b>{sig['sl']:.2f}</b> ({risk_pts:.2f} pts = {CFG['atr_mult']}x ATR)\n"
            f"Then trail {CFG['trail_mult']}x ATR behind the high\n"
            f"Time cap: 24 hours\n\n"
            f"Size: <b>{lots}</b> lots · risk ${risk_usd:.2f} "
            f"({CFG['risk_pct']}% of ${eq:.2f})\n"
            f"Setup: {sig['channel']} breakout with {sig['htf_trend']}\n\n"
            f"<i>{sig['stats_note']}\n{sig['warning']}</i>"
        )
        mid = tg(msg)
        st["alerted"][key] = {"ts": datetime.now(timezone.utc).isoformat(), "msg": mid}
        wj(STATE, st)
        emitted.append(sig)
        log(f"ALERT {sig['side']} {sig['entry_price']} sl {sig['sl']} "
            f"lots {lots} msg={mid}")

    update_ledger(m15)

    led = rj(LEDGER, {})
    wj(SIG, {
        "engine": "gold_daytrader_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "htf_trend": "up" if (trend or 0) > 0 else ("down" if (trend or 0) < 0 else "neutral"),
        "account_equity": round(eq, 2),
        "params": {k: CFG[k] for k in ("channel", "atr_mult", "trail_mult",
                                       "max_bars", "ema_len", "risk_pct")},
        "new_signals": emitted,
        "ledger_stats": led.get("stats", {}),
        "backtest": {"train": {"n": 311, "win": 41.5, "avgR": 0.246, "pf": 1.59, "t": 2.78},
                     "test": {"n": 280, "win": 38.2, "avgR": 0.105, "pf": 1.23, "t": 1.32},
                     "cagr_pct": 170.7, "maxdd_pct": -15.4,
                     "yearly_R": {"2022": 10.0, "2023": 31.5, "2024": 35.0,
                                  "2025": 14.9, "2026": 14.3}},
    })


def main():
    load_env()
    log(f"start {CFG['symbol']} channel={CFG['channel']} "
        f"atr={CFG['atr_mult']} trail={CFG['trail_mult']} long_only={CFG['long_only']}")
    once = "--once" in sys.argv
    while True:
        try:
            cycle()
        except Exception:  # noqa: BLE001
            log("cycle error:\n" + traceback.format_exc())
        if once:
            return 0
        time.sleep(CFG["poll_s"])


if __name__ == "__main__":
    sys.exit(main())
