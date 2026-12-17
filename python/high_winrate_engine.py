#!/usr/bin/env python3
"""
high_winrate_engine.py — the high-win-rate process, live.

WHAT IT IS (measured on this broker's own XAUUSD H1 bars, 2021-2026)
--------------------------------------------------------------------
Setup:
  Trend filter : H1 close above EMA200 (long only)
  Trigger      : H1 close at least 1.5 x ATR(14) BELOW the EMA50
  Entry        : at that H1 close
  Initial stop : 3.0 x ATR below entry
  Target 1     : 0.75 x ATR above entry  -> close 70% of the position there
  Then         : move the stop on the remaining 30% to BREAKEVEN
  Time cap     : 200 H1 bars (~8 days), then exit

Measured results:
  n=141 over 6 years (23.5/yr)   win 80.9%   avgR +0.128   PF 1.64
  train (<=2024)  avgR +0.063    test (>=2025) avgR +0.239 (t +1.70)
  1% risk compounding: +18.9% total, max drawdown -6.2%
  Yearly R: 2021 -0.8, 2022 -2.3, 2023 +1.2, 2024 +7.6, 2025 +8.7, 2026 +3.8
  Neighbouring parameters are all profitable (avgR +0.081 to +0.192) -> plateau
  Spread-robust: still +0.060R at a 1.80 spread.

WHY THE WIN RATE IS HIGH — READ THIS BEFORE TRADING IT
  80.9% is manufactured, deliberately, by banking 70% at a tight target and then
  moving the stop to breakeven. It is not 80% because the system is clairvoyant.
  The real profile is: median WIN +0.150R, median LOSS -1.10R.
  You lose rarely and you lose more than you win. That is the trade-off.

HONEST WEAKNESSES
  * Overall t = 1.55, train t = 0.62. Below significance. Directionally positive,
    not proven.
  * 2021, 2022 and 2023 were flat-to-negative; essentially ALL the profit came
    from 2024-2026, i.e. gold's bull run. This is a gold-uptrend harvester.
  * ~23 trades a year, so the forward ledger takes a long time to confirm it.
  * At a 1.80 spread the 0.75-ATR target version degrades (PF 1.64 -> 1.28).

Signal only. Never places an order.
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

import research_data as RD  # noqa: E402
from amd_scalp_lab import atr_series, resolve  # noqa: E402
from hwr_search import ema_series  # noqa: E402

SHARED = ROOT / "shared"
STATE = SHARED / "hwr_state.json"
LEDGER = SHARED / "hwr_ledger.json"
OUT = SHARED / "hwr_signals.json"
LOG = ROOT / "logs" / "high_winrate.log"

CFG = {
    "symbol": "XAUUSD",
    "tf": "H1",
    "ema_fast": 50,
    "ema_slow": 200,
    "dev_atr": 1.5,       # entry requires close this far below EMA50
    "sl_atr": 3.0,
    "tp1_atr": 0.75,
    "bank_frac": 0.70,    # close 70% at TP1, move stop to breakeven
    "max_bars": 200,
    "risk_pct": 1.0,
    "poll_s": 300,
    "lookforward_bars": 2,   # only alert setups formed in the last N bars
}
SPREAD = 0.58
TOKEN = ""
CHAT = ""


def log(m):
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [hwr] {m}", flush=True)


def load_env():
    global TOKEN, CHAT
    p = ROOT / ".env"
    if p.exists():
        for raw in p.read_text(errors="ignore").splitlines():
            if "=" in raw and not raw.strip().startswith("#"):
                k, _, v = raw.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    TOKEN = os.environ.get("OMNI_TELEGRAM_TOKEN", "")
    CHAT = os.environ.get("OMNI_TELEGRAM_CHAT_ID", "")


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


def equity():
    try:
        a = RD._snapshot().get("account", {}) or {}  # noqa: SLF001
        return float(a.get("equity") or a.get("balance") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def contract(sym="XAUUSD"):
    try:
        ch = RD._snapshot().get("charts", {}).get(sym, {})  # noqa: SLF001
        return float(ch.get("contract_size", 100) or 100)
    except Exception:  # noqa: BLE001
        return 100.0


def detect(bars, atr, ema50, ema200):
    out = []
    for i in range(210, len(bars) - 1):
        a = atr[i]
        if a <= 0:
            continue
        b = bars[i]
        if b["c"] <= ema200[i]:
            continue
        if b["c"] <= ema50[i] - CFG["dev_atr"] * a and b["l"] < ema50[i]:
            out.append({"i": i, "entry": b["c"], "atr": a, "bar_time": b["t"]})
    return out


def cycle():
    st = rj(STATE, {"seen": {}})
    bars = RD.load_bars(CFG["symbol"], CFG["tf"])
    if len(bars) < 260:
        log(f"insufficient bars {len(bars)}")
        return
    atr = atr_series(bars, 14)
    closes = [b["c"] for b in bars]
    ema50, ema200 = ema_series(closes, CFG["ema_fast"]), ema_series(closes, CFG["ema_slow"])
    setups = detect(bars, atr, ema50, ema200)
    eq, cs = equity(), contract()
    emitted = []

    recent = [s for s in setups if s["i"] >= len(bars) - 1 - CFG["lookforward_bars"]]
    for s in recent:
        key = str(s["bar_time"])
        if key in st["seen"]:
            continue
        a = s["atr"]
        entry = s["entry"]
        sl = entry - CFG["sl_atr"] * a
        tp1 = entry + CFG["tp1_atr"] * a
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        risk_usd = eq * CFG["risk_pct"] / 100
        lots = max(0.01, round(risk_usd / risk / cs, 2))
        sig = {"id": key, "engine": "hwr_pullback_v1", "symbol": CFG["symbol"],
               "tf": CFG["tf"], "side": "LONG",
               "entry": round(entry, 2), "sl": round(sl, 2), "tp1": round(tp1, 2),
               "bank_frac": CFG["bank_frac"],
               "plan": f"close {int(CFG['bank_frac']*100)}% at {tp1:.2f}, then move "
                       f"stop on the rest to breakeven {entry:.2f}, hold to "
                       f"{CFG['max_bars']} bars",
               "lots": lots, "risk_usd": round(risk_usd, 2), "equity": round(eq, 2),
               "dev_atr": CFG["dev_atr"], "bar_time": str(s["bar_time"]),
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "stats": "win 80.9% avgR +0.128 PF 1.64 n=141 | test t +1.70",
               "signal_only": True}
        led = rj(LEDGER, {"trades": [], "stats": {}})
        led["trades"].append({**sig, "status": "OPEN", "bar_index": s["i"]})
        wj(LEDGER, led)

        msg = (f"<b>📥 GOLD PULLBACK — {CFG['tf']}</b>\n"
               f"LONG @ <b>{entry:.2f}</b>\n\n"
               f"Close {int(CFG['bank_frac']*100)}% at <b>{tp1:.2f}</b> "
               f"({CFG['tp1_atr']}x ATR)\n"
               f"Then stop to breakeven on the rest\n"
               f"Initial stop <b>{sl:.2f}</b> ({CFG['sl_atr']}x ATR)\n"
               f"Hold max {CFG['max_bars']} bars\n\n"
               f"Size {lots} lots (1% of ${eq:.2f})\n\n"
               f"<i>80.9% win but median loss is -1.10R. "
               f"Losses are rare and bigger than wins.</i>")
        mid = tg(msg)
        st["seen"][key] = {"ts": datetime.now(timezone.utc).isoformat(), "msg": mid}
        emitted.append(sig)
        log(f"ALERT entry={entry:.2f} sl={sl:.2f} tp1={tp1:.2f} lots={lots} msg={mid}")
    wj(STATE, st)

    # forward-resolve the ledger
    led = rj(LEDGER, {"trades": [], "stats": {}})
    changed = False
    for t in led["trades"]:
        if t.get("status") != "OPEN":
            continue
        i = t.get("bar_index")
        if i is None or i >= len(bars) - 1:
            continue
        side = 1
        entry, sl, tp1 = t["entry"], t["sl"], t["tp1"]
        risk = abs(entry - sl)
        # replay the scale-out plan bar by bar
        banked, stop, tp1_hit = 0.0, sl, False
        final = None
        for k in range(1, CFG["max_bars"] + 1):
            j = i + k
            if j >= len(bars):
                break
            b = bars[j]
            if b["l"] <= stop:
                final = banked if tp1_hit else -1.0
                break
            if not tp1_hit and b["h"] >= tp1:
                banked = CFG["bank_frac"] * ((tp1 - entry) / risk)
                tp1_hit, stop = True, entry
        if final is None:
            if len(bars) - 1 - i < CFG["max_bars"]:
                continue                       # still open
            rem = (bars[min(i + CFG["max_bars"], len(bars) - 1)]["c"] - entry) / risk
            final = banked + (1 - CFG["bank_frac"]) * rem if tp1_hit else rem
        net = final - SPREAD / risk
        t.update(status="WIN" if net > 0 else "LOSS", r=round(net, 3),
                 resolved_at=datetime.now(timezone.utc).isoformat())
        changed = True
    if changed:
        closed = [t for t in led["trades"] if t.get("status") in ("WIN", "LOSS")]
        if closed:
            n = len(closed)
            w = sum(1 for t in closed if t["status"] == "WIN")
            tot = sum(t.get("r") or 0 for t in closed)
            led["stats"] = {"closed": n, "win_rate": round(w / n * 100, 1),
                            "avg_r": round(tot / n, 3), "total_r": round(tot, 2),
                            "backtest_reference": {"win": 80.9, "avgR": 0.128,
                                                   "pf": 1.64, "n": 141},
                            "updated_at": datetime.now(timezone.utc).isoformat()}
    wj(LEDGER, led)

    wj(OUT, {"engine": "hwr_pullback_v1", "generated_at": datetime.now(timezone.utc).isoformat(),
             "tf": CFG["tf"], "equity": round(eq, 2),
             "config": {k: CFG[k] for k in ("ema_fast", "ema_slow", "dev_atr",
                                            "sl_atr", "tp1_atr", "bank_frac",
                                            "max_bars", "risk_pct")},
             "new_signals": emitted,
             "total_setups_hist": len(setups),
             "ledger_stats": led.get("stats", {})})


def main():
    load_env()
    log("start hwr_pullback_v1")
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
