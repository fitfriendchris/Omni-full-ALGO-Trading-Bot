# AMD / ICT Scalp Test — Verdict

> **UPDATE (same day):** this document tested the sweep with fixed R targets and
> no size/deceleration gates. A sharper test implementing the full specified
> sequence — 25-500 pip breakout gate, 25-50 pip manipulation gate,
> deceleration, quarter/fib/FVG/order-block confluence, hard 2:1 RR — is in
> `AMD_V3_SEQUENCE.md`. Its conclusions are more nuanced: M15 still fails under
> every configuration, the pip-size gates are counterproductive, but the
> deceleration condition and the 2:1 RR filter are genuinely useful, and one H1
> configuration is positive in both train and test. Read that document first.


Tested 2026-12-17. Hypothesis supplied by the user: apply ICT concepts to scalp
trades only, targeting opposing liquidity, using the AMD cycle — Accumulation,
Manipulation, Distribution.

Reproduce:

    cd ~/Omni-full-ALGO-Trading-Bot/python
    ../.venv/bin/python3 amd_scalp_lab.py        # reversal: 32 configurations
    ../.venv/bin/python3 amd_continuation.py     # mirror: 12 configurations

---

## The rule set that was tested

Encoded as a mechanical system, because a concept that cannot be written down
cannot be tested:

1. **Accumulation** — price builds a range. Two definitions tested:
   - session range, 00:00–07:00 broker (the Asian box), and
   - a rolling range that only qualifies when its width is compressed versus
     recent ATR (i.e. genuine consolidation, not just any window).
2. **Manipulation** — a bar wicks beyond one boundary by 10%–150% of the range
   width, then **closes back inside**. That is the stop-run.
3. **Distribution** — enter against the sweep at that bar's close, target the
   **opposing liquidity** (the far boundary of the accumulation range), stop
   beyond the sweep extreme.

Discipline: entry at close, **stop wins ties**, live 0.58 spread charged, no
overlapping positions, parameters chosen on train (≤ 2024-12-31) and validated
on unseen test (≥ 2025-01-01).

## Data available per timeframe

| TF | Bars | Span | Usable for scalping? |
|---|---|---|---|
| M1 | 800 | ~7 hours | **No** — no backtest possible |
| M5 | 400 | ~1 day | **No** |
| M30 | 200 | ~1 week | **No** |
| M15 | 100,000 | 2022-09 → 2026-12 | Yes — finest usable granularity |
| H1 | 30,000 | 2021-11 → 2026-12 | Yes |
| H4 | 15,000 | 2017-03 → 2026-12 | Yes |
| D1 | 2,000 | 2019-03 → 2026-12 | Yes |

The honest constraint: there is no M1/M5 history to scalp-test on. Anyone
showing you M1 ICT scalp backtests on this feed is fabricating the data.

---

## Result 1 — AMD reversal (the classic ICT reading) fails on every timeframe

Average R per trade. Negative everywhere.

| Timeframe | Best reversal variant | Train avgR | Test avgR | Test PF |
|---|---|---|---|---|
| M15 | session accumulation, hold 4 | −0.200 (t −4.91) | −0.075 (t −1.76) | 0.79 |
| M15 | rolling compression lb=64 | −0.165 (t −5.20) | −0.096 (t −2.73) | 0.78 |
| H1 | session accumulation, hold 2 | −0.157 (t −5.30) | −0.133 (t −3.79) | 0.60 |
| H1 | rolling compression lb=24 | −0.110 (t −3.38) | −0.035 (t −0.88) | 0.89 |
| H4 | rolling compression lb=12 | −0.028 (t −1.09) | −0.015 (t −0.24) | 0.95 |
| D1 | rolling compression lb=3 | −0.012 (t −0.29) | +0.024 (t +0.33) | 1.11 |

**1 of 32 configurations passed, and that one is noise:** D1 with a fixed 2R
target gave train +0.010 (t +0.18) and test +0.022 (t +0.22). Both are
statistically zero; it only "passes" because a t-stat of 0.2 is technically
positive. Its yearly breakdown swings between −2.3R and +2.9R with no pattern.

Profit factor across the intraday reversal tests sits in a tight band of
**0.60 to 0.79**. That consistency is the finding: this is not a
bad-luck sample, it is a systematically losing premise.

### Two ablations worth keeping

- **The accumulation filter does real work, but not enough.** Removing it makes
  things worse — M15 goes from −0.200R to **−0.310R**. So requiring genuine
  consolidation is a genuine improvement of about +0.11R. It just cannot cover
  the cost of being wrong about direction.
- **Targeting opposing liquidity is not better than a fixed target.** M15:
  opposing −0.212R versus fixed 2R −0.191R. H1: −0.182R versus −0.168R. The
  "target the opposing pool" idea is slightly *worse* than a dumb 2R target,
  because the pool is often too far to reach inside a scalp's time budget.

---

## Result 2 — the mirror test: sweeps continue more often than they reverse

Since the reversal loses at PF ~0.70, the same trigger was traded in the
opposite direction — go **with** the sweep, expecting the swept extreme to be
taken again.

| Timeframe | Variant | Train avgR | Test avgR | Test PF |
|---|---|---|---|---|
| M15 | rolling compression lb=64, hold 16 | +0.004 (t +0.18) | +0.020 (t +1.05) | 1.12 |
| H1 | session accumulation, hold 8 | −0.140 (t −2.02) | **+0.107 (t +2.38)** | 1.36 |
| H1 | session accumulation, hold 4 | −0.096 (t −1.50) | **+0.080 (t +2.43)** | 1.41 |
| H4 | rolling compression lb=12 | −0.042 (t −1.89) | +0.030 (t +0.74) | 1.17 |
| D1 | rolling compression lb=5 | +0.020 (t +0.39) | −0.135 (t −1.94) | 0.44 |

The mirror is consistently **better than the reversal by roughly +0.12 to
+0.25R**, which tells you something real about gold microstructure: **the sweep
tends to continue, not reverse.** ICT's manipulation→distribution model assumes
the reversal; on this instrument that assumption is backwards.

But better is not profitable. The only configuration passing both windows is M15
rolling lb=64 hold=16 at train +0.004R (t +0.18) — indistinguishable from zero.
The attractive H1 numbers (+0.08R to +0.11R, t ≈ 2.4) appear **only in the test
window and fail the train window**, which is the textbook signature of a
regime artefact rather than an edge.

---

## Conclusion — stated plainly

**You cannot make this profitable on any timeframe with this data.** Not because
the test was too strict, but because the underlying premise is wrong for gold:

1. Taking opposing liquidity against a sweep is a losing trade on M15, H1, H4
   and D1, at PF 0.60–0.79.
2. The accumulation precondition genuinely helps (+0.11R) but nowhere near
   enough to flip the sign.
3. Targeting opposing liquidity is worse than a fixed 2R target.
4. Trading the sweep's continuation instead is directionally correct and still
   lands at ~0.00R after the 0.58 spread.

What would have to change for this to work: the continuation variant carries a
real directional signal of roughly +0.2R versus the reversal. That signal is
currently eaten by the spread and by a stop/target geometry that is too loose
for a scalp. Tightening the entry to a limit inside the sweep wick, and cutting
the target to something reachable inside a few bars, is the only remaining
plausible route — and on the evidence so far I would expect it to land at zero
too, not to produce an edge.

## What is still the best available answer

The trend-following system in `docs/GOLD_DAYTRADING_PLAYBOOK.md` remains the
only thing on this feed that survives train selection and unseen validation:
H1 EMA200 trend + M15 55-bar breakout + 2.5×ATR stop + 3×ATR trail, long only,
+0.246R train / +0.105R test, positive every year 2022-2026, +170.7% at 1% risk
with −15.4% max drawdown, at the live 0.58 spread.
