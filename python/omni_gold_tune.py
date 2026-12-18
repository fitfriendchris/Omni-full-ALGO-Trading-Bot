"""omni_gold_tune.py — grid search CFG knobs on real MT5 XAUUSD data.

Walks the day bucket (M15/M5, 12-month window) for each combo and ranks by
expectancy. Swing bucket is re-scored for the best combo. Nothing touches
live rules.json.
"""
import itertools
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import omni_gold_backtest as bt

RANK_DIR = bt.OUTPUT_DIR / "tuning"
RANK_DIR.mkdir(parents=True, exist_ok=True)

SAMPLE = 4  # evaluate every 4th M15 bar for speed
bt_tune_sample = SAMPLE  # used in the grid loop


def main():
    m5 = bt.load_mt5_csv(bt.DATA_DIR / "hist_XAUUSD_m5.csv", max_bars=220_000)
    m15 = bt.load_mt5_csv(bt.DATA_DIR / "hist_XAUUSD_m15.csv", max_bars=280_000)
    h1 = bt.load_mt5_csv(bt.DATA_DIR / "hist_XAUUSD_h1.csv", max_bars=70_000)
    h4 = bt.resample_to_h4(h1)
    d1 = bt.resample_to_d1(h1)

    day_start = max(0, len(m15) - bt.DAY_WINDOW_MONTHS * 30 * 96)
    t0 = time.time()
    results = []
    grid = list(itertools.product(
        (True, False),          # killzone
        (2.0, 2.5, 3.0),        # rr
        (0, 4, 12),             # cooldown
        (40, 50, 60),           # min_score
    ))
    print(f"{len(grid)} combos | walk {len(m15)-day_start} M15 bars (every {SAMPLE}th)")
    for killzone, rr, cooldown, min_score in grid:
        bt.CFG.update(killzone=killzone, rr=rr, cooldown_bars=cooldown, min_score=min_score)
        sigs = bt.generate_signals_for_bars(
            bt.new_engine_signal, d1, h4, m15, m5, start_i=day_start, stride=bt_tune_sample)
        trades = bt.simulate_trades(m15, sigs, one_position=True, cooldown_bars=cooldown)
        met = bt.report_metrics(trades)
        met.update(killzone=killzone, rr=rr, cooldown=cooldown, min_score=min_score)
        results.append(met)
        print(f"kz={int(killzone)} rr={rr} cd={cooldown} ms={min_score} → "
              f"trades={met.get('trades',0)} wr={met.get('win_rate','-')} "
              f"pf={met.get('profit_factor','-')} avgR={met.get('avg_r','-')}")
        with open(RANK_DIR / "grid_results.json", "w") as f:
            json.dump(results, f, indent=1, default=str)

    scored = [r for r in results if r.get("trades", 0) >= 300]
    scored.sort(key=lambda r: r.get("avg_r", -9), reverse=True)
    print("\nTOP 5 by expectancy (trades>=300):")
    for r in scored[:5]:
        print(r)
    if scored:
        best = scored[0]
        bt.CFG.update(killzone=best["killzone"], rr=best["rr"],
                      cooldown_bars=best["cooldown"], min_score=best["min_score"])
        sigs = bt.generate_signals_for_bars(bt.new_engine_signal, d1, h4, m15, m5, start_i=day_start)
        full = bt.report_metrics(bt.simulate_trades(m15, sigs, one_position=True,
                                                    cooldown_bars=best["cooldown"]))
        print("\nBEST combo on full-resolution walk:", json.dumps(full, indent=1, default=str))
        with open(RANK_DIR / "best_day.json", "w") as f:
            json.dump({"config": best, "full_metrics": full}, f, indent=1, default=str)
    print(f"\nTotal tuning time: {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
