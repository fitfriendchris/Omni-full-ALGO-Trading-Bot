#!/usr/bin/env python3
"""
amd_scanner.py — real-time AMD scanner across M15 / H1 / H4.

WHAT IT DOES every cycle:
  * loads fresh bars for XAUUSD on M15, H1 and H4 (bridge direct, no Yahoo
    fallback — see research_data.py for why that matters)
  * runs the accumulation -> breakout -> manipulation -> deceleration sequence
    detector on each timeframe
  * for every new (previously unseen) sequence, scores CONFLUENCE at the entry:
      - quarter-theory levels of the accumulation range and the dealing range
      - Fibonacci retracements of the manipulation leg (0.382/0.5/0.618/0.786)
      - fair value gap
      - order block
  * attaches the nearest liquidity targets (PDH/PDL, PWH/PWL, PMH/PML, session
    highs/lows) with the MEASURED hit probability for that distance, taken from
    shared/liquidity_probs.json
  * checks multi-timeframe agreement: a higher-Timeframe setup is only reported
    as confirmed if the lower timeframe shows the same manipulation structure
  * pushes a Telegram alert and appends to shared/amd_scan_ledger.json, which is
    resolved forward so the sequence is audited on live data, not just backtests

Config note: the ablation showed the 25-500 pip breakout gate and the 25-50 pip
manipulation gate DEGRADE performance, while the 2:1 RR filter improves it. So
the live scanner uses the H1 configuration that was positive in both windows:
size gates OFF, RR>=2 ON. Both remain configurable.

Signal-only. Never places an order.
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
from amd_v3 import CFG, PIP, SPREAD, find_setups  # noqa: E402

SHARED = ROOT / "shared"
STATE = SHARED / "amd_scan_state.json"
LEDGER = SHARED / "amd_scan_ledger.json"
OUT = SHARED / "amd_scan_live.json"
LOG = ROOT / "logs" / "amd_scanner.log"

TIMEFRAMES = ["M15", "H1", "H4"]
RISK_PCT = 1.0
POLL_S = 120

TOKEN = ""
CHAT = ""


def log(m):
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [amd] {m}", flush=True)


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
        d = RD._snapshot()  # noqa: SLF001
        a = d.get("account", {}) or {}
        return float(a.get("equity") or a.get("balance") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def contract(sym="XAUUSD"):
    try:
        d = RD._snapshot()  # noqa: SLF001
        return float((d.get("charts", {}).get(sym, {}) or {}).get("contract_size", 100) or 100)
    except Exception:  # noqa: BLE001
        return 100.0


def prob_for(name, dist_atr, probs):
    """Measured hit probability for this level type at this distance."""
    node = (probs.get("table", {}) or {}).get(name) or {}
    for b, v in node.items():
        try:
            lo, hi = [float(x.replace(" ATR", "")) for x in b.split("-", 1)]
        except Exception:  # noqa: BLE001
            continue
        if lo <= dist_atr < hi and v.get("pct") is not None:
            return v["pct"], v["n"]
    return None, 0


def nearest_targets(price, atr, probs):
    """Nearest liquidity levels with measured hit probability."""
    try:
        d = RD._snapshot()  # noqa: SLF001
        ch = d.get("charts", {}).get("XAUUSD", {})
    except Exception:  # noqa: BLE001
        return []
    cand = {}
    for src, name in (("pdh", "PDH"), ("pdl", "PDL"), ("pwh", "PWH"),
                      ("pwl", "PWL"), ("pmh", "PMH"), ("pml", "PML")):
        v = ch.get(src)
        if isinstance(v, (int, float)) and v > 0:
            cand[name] = float(v)
    out = []
    for name, lv in cand.items():
        dist = abs(lv - price)
        if atr <= 0:
            continue
        da = dist / atr
        pct, n = prob_for(name, da, probs)
        if pct is None:
            continue
        out.append({"level": name, "price": round(lv, 2),
                    "dir": "up" if lv > price else "down",
                    "dist_atr": round(da, 2),
                    "hit_prob_pct": pct, "samples": n})
    out.sort(key=lambda x: x["dist_atr"])
    return out[:6]


def mtf_agree(setup_tf, side, setups_by_tf):
    """Higher TF setup is confirmed if a lower TF shows the same direction."""
    order = TIMEFRAMES
    if setup_tf not in order:
        return None
    idx = order.index(setup_tf)
    lower = [t for t in order[:idx]]
    if not lower:
        return None
    for lt in lower:
        if any(s["side"] == side for s in setups_by_tf.get(lt, [])):
            return lt
    return None


def cycle():
    st = rj(STATE, {"seen": {}})
    probs = rj(SHARED / "liquidity_probs.json", {})
    eq = equity()
    cs = contract()
    cfg = dict(CFG)
    # Exact validated configuration (H1): size gates OFF, deceleration gate OFF,
    # 2:1 RR ON. All three toggles matter — running with use_slow=True gives
    # train +0.401/test -0.043 (fails), the validated set gives +0.249/+0.221.
    cfg["use_bo_gate"] = False
    cfg["use_man_gate"] = False
    cfg["use_slow"] = False
    cfg["use_rr_gate"] = True

    setups_by_tf, bars_by_tf, report = {}, {}, {}
    for tf in TIMEFRAMES:
        try:
            bars = RD.load_bars("XAUUSD", tf)
        except Exception as e:  # noqa: BLE001
            log(f"{tf}: load failed {e}")
            continue
        if len(bars) < cfg["acc_bars"] + 60:
            continue
        atr = atr_series(bars, 14)
        ss = find_setups(bars, atr, cfg)
        setups_by_tf[tf] = ss
        bars_by_tf[tf] = bars
        report[tf] = {"bars": len(bars), "last_bar": str(bars[-1]["t"]),
                      "setups_total": len(ss),
                      "atr": round(atr[-1], 2) if atr else None}

    emitted = []
    for tf in TIMEFRAMES:
        ss = setups_by_tf.get(tf, [])
        if not ss:
            continue
        # Only act on sequences formed in the last few BARS. Using the last few
        # SETUPS instead would alert weeks-old history on first start.
        recent = [x for x in ss if x["i"] >= len(bars_by_tf[tf]) - 8]
        for s in recent:
            key = f"{tf}-{s['side']}-{str(s['date'])[:19]}"
            if key in st["seen"]:
                continue
            risk_pts = s["risk"]
            if risk_pts <= 0:
                continue
            lots = max(0.01, round((eq * RISK_PCT / 100) / risk_pts / cs, 2))
            confirm = mtf_agree(tf, s["side"], setups_by_tf)
            sig = {
                "id": key, "tf": tf, "side": "LONG" if s["side"] > 0 else "SHORT",
                "entry": round(s["entry"], 2), "sl": round(s["sl"], 2),
                "tp": round(s["tp"], 2), "rr": s["rr"],
                "risk_pts": round(risk_pts, 2), "lots": lots,
                "confluence": s.get("confluence_entry", []) + s.get("confluence_stop", []),
                "has_fvg": s.get("has_fvg"), "has_ob": s.get("has_ob"),
                "manipulation_pts": s.get("pull"), "breakout_pts": s.get("leg"),
                "mtf_confirmed_by": confirm,
                "bar_time": str(s["date"]),
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "signal_only": True,
            }
            led = rj(LEDGER, {"trades": [], "stats": {}})
            led["trades"].append({**sig, "status": "OPEN"})
            wj(LEDGER, led)

            arrow = "🟢 LONG" if s["side"] > 0 else "🔴 SHORT"
            msg = (f"<b>⚡ AMD SEQUENCE — {tf} XAUUSD</b>\n"
                   f"{arrow} @ <b>{sig['entry']:.2f}</b>\n\n"
                   f"Accumulation broke out {sig['breakout_pts']:.2f} pts, "
                   f"manipulated {sig['manipulation_pts']:.2f} pts, then slowed.\n"
                   f"Entry {sig['entry']:.2f} · Stop <b>{sig['sl']:.2f}</b> · "
                   f"Target <b>{sig['tp']:.2f}</b> ({sig['rr']}:1)\n"
                   f"Size {lots} lots (1% of ${eq:.2f})\n")
            if sig["confluence"]:
                msg += f"Confluence: {', '.join(sig['confluence'][:5])}\n"
            if sig["has_fvg"]:
                msg += "FVG at entry\n"
            if sig["has_ob"]:
                msg += "Order block at trigger\n"
            if confirm:
                msg += f"Multi-TF confirmed by {confirm}\n"
            mid = tg(msg)
            st["seen"][key] = {"ts": datetime.now(timezone.utc).isoformat(), "msg": mid}
            emitted.append(sig)
            log(f"ALERT {tf} {sig['side']} entry={sig['entry']} sl={sig['sl']} "
                f"tp={sig['tp']} rr={sig['rr']} msg={mid}")

    wj(STATE, st)

    # resolve open ledger rows on their own timeframe
    led = rj(LEDGER, {"trades": [], "stats": {}})
    changed = False
    for t in led["trades"]:
        if t.get("status") != "OPEN":
            continue
        bars = bars_by_tf.get(t["tf"])
        if not bars:
            continue
        idx = next((k for k, b in enumerate(bars)
                    if str(b["t"])[:19] == str(t["bar_time"])[:19]), None)
        if idx is None:
            continue
        res = resolve(bars, idx, 1 if t["side"] == "LONG" else -1,
                      t["entry"], t["sl"], t["tp"], CFG["max_bars"])
        if res is None:
            continue
        r, held = res
        bars_since = len(bars) - 1 - idx
        # still running: exited nowhere yet and the time cap has not elapsed
        if held >= CFG["max_bars"] and bars_since < CFG["max_bars"]:
            t["unrealised_r"] = round(r, 2)
            changed = True
            continue
        net = r - SPREAD / t["risk_pts"] if t["risk_pts"] else r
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
                            "updated_at": datetime.now(timezone.utc).isoformat()}
    wj(LEDGER, led)

    px = None
    latest = setups_by_tf.get("M15") or []
    try:
        d = RD._snapshot()  # noqa: SLF001
        ch = d.get("charts", {}).get("XAUUSD", {})
        px = float(ch.get("bid") or 0)
    except Exception:  # noqa: BLE001
        pass

    wj(OUT, {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "price": round(px, 2) if px else None,
        "equity": round(eq, 2),
        "config": {"size_gates": "off (ablation)", "rr_gate": CFG["min_rr"],
                   "pip": PIP, "spread": SPREAD},
        "timeframes": report,
        "new_signals": emitted,
        "nearest_targets": nearest_targets(px, report.get("M15", {}).get("atr") or 0, probs) if px else [],
        "ledger_stats": led.get("stats", {}),
        "backtest_reference": {
            "h1_only_rr2": {"train_avgR": 0.249, "train_t": 1.48,
                            "test_avgR": 0.221, "test_t": 1.03},
            "m15": "fails on every variant",
        },
    })


def main():
    load_env()
    log("start timeframes=" + ",".join(TIMEFRAMES))
    once = "--once" in sys.argv
    while True:
        try:
            cycle()
        except Exception:  # noqa: BLE001
            log("cycle error:\n" + traceback.format_exc())
        if once:
            return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())
