"""
omni_gold_audit.py — Generate manual-audit file of M15/M5 OBs and FVGs for the last 5 sessions.

Run: python omni_gold_audit.py
Output: python/omni_gold_results/omni_gold_audit.json
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from omni_gold_engine import Bar, find_order_blocks, find_fvgs, mark_fvg_mitigations
from omni_gold_backtest import load_mt5_csv, DATA_DIR

OUTPUT_DIR = ROOT / "python" / "omni_gold_results"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def main():
    m15 = load_mt5_csv(DATA_DIR / "hist_XAUUSD_m15.csv", max_bars=30_000)
    m5 = load_mt5_csv(DATA_DIR / "hist_XAUUSD_m5.csv", max_bars=30_000)

    def audit_sessions(bars: list[Bar], timeframe: str) -> list[dict]:
        sessions: dict[str, list[Bar]] = {}
        for b in bars:
            d = b.time.strftime("%Y-%m-%d")
            sessions.setdefault(d, []).append(b)
        dates = sorted(sessions.keys())[-5:]
        out: list[dict] = []
        for d in dates:
            sbars = sessions[d]
            obs = find_order_blocks(sbars, displacement_atr_mult=1.0)
            fvgs = find_fvgs(sbars, min_size_atr_frac=0.03)
            mark_fvg_mitigations(sbars, fvgs)
            out.append({
                "date": d,
                "timeframe": timeframe,
                "session": "LONDON/NY" if any(7 <= b.time.hour < 17 for b in sbars) else "ASIA/NY_CLOSE",
                "bars": len(sbars),
                "open": round(sbars[0].open, 3),
                "close": round(sbars[-1].close, 3),
                "order_blocks": [
                    {
                        "side": ob.side,
                        "anchor_time": ob.anchor_time.isoformat(),
                        "top": round(ob.top, 3),
                        "bot": round(ob.bot, 3),
                        "body_top": round(ob.body_top, 3),
                        "body_bot": round(ob.body_bot, 3),
                        "mitigated": ob.mitigated,
                        "breaker": ob.breaker,
                        "strength": ob.strength,
                    }
                    for ob in obs
                ],
                "fvgs": [
                    {
                        "side": fvg.side,
                        "middle_time": fvg.middle_time.isoformat(),
                        "top": round(fvg.top, 3),
                        "bot": round(fvg.bot, 3),
                        "consequent_encroachment": round(fvg.consequent_encroachment, 3),
                        "mitigated": fvg.mitigated,
                        "size": round(fvg.size, 3),
                    }
                    for fvg in fvgs
                ],
            })
        return out

    audit = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": "XAUUSD (proxy GC=F)",
        "M15": audit_sessions(m15, "M15"),
        "M5": audit_sessions(m5, "M5"),
    }

    out_path = OUTPUT_DIR / "omni_gold_audit.json"
    with open(out_path, "w") as f:
        json.dump(audit, f, indent=2)
    print(f"Audit written to {out_path}")


if __name__ == "__main__":
    main()
