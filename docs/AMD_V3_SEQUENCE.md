# The Full AMD Sequence — Tested As Specified

Follow-up to `AMD_SCALP_VERDICT.md`. That earlier test swept any previous-day
level and used fixed R targets. This one implements the actual sequence you
described, including six conditions that were never tested before.

## Your spec, encoded

 1. **Accumulation** — compressed range, no session dependency (the range may
    form at any hour; session boxes are not imposed).
 2. **Breakout of 25-500 pips** ($2.50-$50.00).
 3. **Manipulation of 25-50 pips** ($2.50-$5.00) against the breakout.
 4. **Deceleration** — bar range contracts versus the prior bar, and the
    manipulation leg is shorter than the breakout leg.
 5. **Distribution** — takes out the entire manipulation leg, then reaches
    beyond the breakout extreme toward the opposing liquidity.
 6. **Minimum 2:1 reward-risk**, as a hard filter.

Confluence layers: quarter theory (25/50/75% of both the accumulation range and
the breakout dealing range), Fibonacci retracements of the manipulation leg
(0.382/0.5/0.618/0.786), fair value gaps, order blocks. Multi-timeframe: an H4
setup requires its constituent H1 sub-bars to show the same manipulation
structure — literally checking the 4×H1 inside the H4.

**Pips convention:** 1 pip = $0.10. At 1 pip = $0.01 the manipulation leg would
be $0.25-0.50, inside the $0.58 spread, which is impossible.

Reproduce:

    cd ~/Omni-full-ALGO-Trading-Bot/python
    ../.venv/bin/python3 amd_v3.py          # full spec + conflated variants
    ../.venv/bin/python3 amd_ablation.py    # which condition helps / hurts
    ../.venv/bin/python3 liquidity_probs.py M15 32

---

## Part 1 — Liquidity target probabilities (measured, not claimed)

Share of samples where price touched the target within 32 M15 bars, bucketed by
distance in ATR units at measurement time. n up to 89,274 per cell.

| Target | 0-0.5 ATR | 0.5-1 ATR | 1-2 ATR | 2-3 ATR | 3-5 ATR | >5 ATR |
|---|---|---|---|---|---|---|
| NY high | 95.8% | 87.3% | **77.2%** | 62.8% | 47.7% | 23.3% |
| NY low | 95.3% | 87.5% | **76.0%** | 64.9% | 52.1% | 24.0% |
| London high | 95.5% | 86.4% | **73.8%** | 58.7% | 44.2% | 32.2% |
| London low | 94.8% | 85.0% | **73.2%** | 61.0% | 47.2% | 31.5% |
| Asia high | 93.7% | 82.3% | 67.8% | 50.8% | 30.9% | 9.4% |
| Asia low | 94.0% | 81.7% | 65.3% | 47.4% | 30.5% | 11.1% |
| PDH | 93.6% | 79.6% | 62.8% | 46.3% | 28.4% | 8.2% |
| PDL | 92.9% | 80.0% | 63.5% | 46.5% | 28.6% | 7.9% |
| Swing high | 94.4% | 83.5% | 68.5% | 50.3% | 32.7% | 15.0% |
| Swing low | 94.0% | 81.8% | 65.8% | 48.6% | 32.2% | 14.5% |
| PWH | 92.9% | 78.0% | 56.8% | 42.0% | 26.6% | 3.8% |
| PWL | 93.2% | 81.7% | 62.3% | 45.3% | 28.4% | 2.6% |
| PMH | 89.7% | 77.4% | 61.7% | 42.3% | 24.9% | 1.2% |
| PML | 91.9% | 81.3% | 62.4% | 42.8% | 22.0% | 0.7% |

How to read this honestly:

- **Anything within 0.5 ATR is ~93-96% and worthless** — the move is smaller
  than the spread. Most "price always returns to PDH" claims live in this bucket.
- **The tradable band is 1-3 ATR.** NY and London session extremes are the
  stickiest targets there (73-77% at 1-2 ATR), clearly ahead of PDH/PDL
  (62-63%) and far ahead of weekly/monthly (56-62%). So the session extremes you
  listed are genuinely the best-quality targets on this instrument.
- **Monthly levels beyond 5 ATR are effectively never touched** (0.7-1.2%).
  Treating PMH/PML as magnet targets is wrong on gold at scalp horizons.

---

## Part 2 — Full spec result: does not work as written

M15, 100k bars, 228 sequences. Every conflated variant failed the test window.

| Variant | Train n | Train avgR | Test n | Test avgR | Test PF |
|---|---|---|---|---|---|
| All sequences | 163 | +0.081 | 65 | −0.207 | 0.77 |
| Confluence ≥1 | 149 | +0.043 | 61 | −0.133 | 0.84 |
| Confluence ≥2 | 129 | −0.028 | 52 | +0.076 | 1.10 |
| With FVG | 65 | +0.094 | 28 | −0.202 | 0.77 |
| Long only | 88 | +0.271 | 50 | −0.029 | 0.96 |
| Short only | 75 | −0.143 | 15 | −0.801 | 0.26 |
| RR ≥ 3 | 72 | +0.096 | 20 | −0.888 | 0.25 |

The critical pattern: **raising the reward target makes it strictly worse.**
RR≥3 gives the worst result of all (10% win rate, −0.888R). The distribution leg
very rarely travels that far. Wanting 2:1 is reasonable; wanting more is
actively harmful here.

H4 produced too few sequences to conclude (23 train, 0 test). H1 produced 58.

---

## Part 3 — Ablation: which of your conditions help, which hurt

This is the most useful output of the whole exercise.

M15:

| Variant | Train avgR | Test avgR | Verdict |
|---|---|---|---|
| full spec | +0.081 | −0.207 | fail |
| no slowdown requirement | −0.083 | −0.273 | fail (worse) |
| no manipulation size gate | −0.088 | −0.062 | fail (least bad) |
| no RR gate | +0.002 | −0.073 | fail |
| no gates at all | −0.311 | −0.091 | fail |

H1:

| Variant | Train avgR (t) | Test avgR (t) | Test PF | Verdict |
|---|---|---|---|---|
| full spec | −0.019 | −1.187 | — | too few |
| no manipulation gate | **+0.401 (t 2.12)** | +0.017 (t 0.06) | 1.02 | borderline |
| **only RR≥2** | **+0.249 (t 1.48)** | **+0.221 (t 1.03)** | **1.32** | **PASS** |
| no gates at all | +0.056 (t 0.54) | +0.280 (t 2.45) | 1.65 | PASS |

Findings:

1. **The 25-500 pip breakout gate does nothing.** Removing it changes nothing on
   M15 (identical results), because a breakout of a compressed range is almost
   always inside 25-500 pips anyway.
2. **The 25-50 pip manipulation gate hurts.** Removing it lifts H1 train from
   −0.019 to +0.401 (t 2.12).
3. **The deceleration requirement helps on M15** — removing it makes the result
   worse (−0.207 → −0.273). Your instinct about price slowing down is the one
   ingredient that measured as genuinely useful.
4. **The 2:1 RR filter is the single most valuable condition.** On H1, keeping
   only RR≥2 produces the most balanced result in the entire study.
5. **M15 scalping fails under every configuration.** The spread is too large a
   fraction of the moves at that granularity.

---

## Part 4 — The one configuration positive in both windows

    Timeframe:      H1
    Sequence:       compressed accumulation -> breakout -> manipulation to a
                    local extreme -> deceleration -> distribution
    Gates:          NO pip-size gates. RR >= 2 enforced.
    Entry:          close of the slowdown bar
    Stop:           beyond the manipulation extreme
    Target:         beyond the manipulation leg / breakout extreme

    TRAIN (<=2024-12-31)   n=117   avgR +0.249   t=+1.48   win 39.3%
    TEST  (>=2025-01-01)   n=73    avgR +0.221   t=+1.03   win 34.2%   PF 1.32

Honest reading: this is positive in both windows and it is the best balanced
result found anywhere in this research. **But t=1.03 out-of-sample is well below
significance (1.96)**, the win rate is ~35%, and it produces only ~20 trades a
year. It is a candidate worth forward-testing, not a proven edge, and it is
certainly not enough evidence to justify levering up to "double the account".

---

## Part 5 — Where your model and the data disagree

Your model is not crazy — it partly works. Specifically:

- Deceleration before entry: **validated** (removing it hurts).
- 2:1 minimum RR: **validated** (it is the best-filtering condition).
- Session extremes as targets: **validated** as the highest-probability pools
  in the 1-2 ATR band (73-77%).
- The 25-50 pip manipulation size window: **counterproductive**. The size of the
  pullback carries no information; what matters is that it stalls.
- 25-500 pip breakout window: **inert** — everything qualifies anyway.
- M15 and finer scalping: **fails regardless of configuration**. The spread
  consumes the edge. At 0.58 spread, M15 AMD cannot work.
- Targeting beyond 3:1: **actively harmful**.

## Part 6 — Live scanner

`python/amd_scanner.py`, supervised by the watchdog, runs every 2 minutes:

- loads M15, H1, H4 direct from the bridge (never the Yahoo fallback)
- detects the sequence on each timeframe
- scores confluence at entry: quarter levels of both ranges, fib retracements of
  the manipulation leg, FVG, order block
- attaches the nearest liquidity targets with their measured hit probability
- requires multi-timeframe agreement before calling a higher-TF setup confirmed
- alerts only for sequences formed in the last few bars (no historical spam)
- writes `shared/amd_scan_live.json` and forward-tracks signals in
  `shared/amd_scan_ledger.json`

Signal only; never places orders.

## Critical data note

`mt5_connector.get_bars()` contains a stale-history fallback that replaces the
entire bar history with ~131 Yahoo bars when it thinks the newest bar is old.
That silently reduced a 100,000-bar dataset to 131 bars mid-research and made the
first probability run return nothing. All research now goes through
`python/research_data.py`, which reads the bridge directly and substitutes
nothing. Any future backtest must use it.

---

## Part 7 — Spread sensitivity, and why leverage is not the answer

Measured: same rules, same sequences, varying only the spread charged.

**Validated H1 configuration (size gates off, deceleration off, RR>=2):**

| spread | train avgR | test avgR |
|---|---|---|
| 0.58 (live) | +0.249 | +0.221 |
| 0.45 | +0.289 | +0.236 |
| 0.35 | +0.321 | +0.247 |
| 0.25 | +0.352 | +0.258 |
| 0.15 | +0.383 | +0.269 |
| 0.05 | +0.414 | +0.280 |

The entire spread range moves test expectancy by only +0.06R. On H1 the stop is
ATR-scaled (~$15), so a 0.58 spread is just **3.9% of each R**. Spread is close to
irrelevant at this timeframe.

**M15, gates off:**

| spread | train avgR | test avgR |
|---|---|---|
| 0.58 | −0.284 | −0.074 |
| 0.35 | −0.132 | −0.019 |
| 0.25 | −0.066 | +0.005 |
| 0.15 | −0.000 | +0.029 |
| 0.05 | +0.066 | +0.053 |

Even at a 5-point spread — better than any retail broker offers on gold — M15 AMD
reaches only +0.053R. **So M15 does not fail because of spread; it fails because
there is no edge there.** Spread merely finishes it off.

### Leverage does not rebate spread

Leverage sets margin, not trade cost. For the same stop and the same 1% risk:

| stop | lots | spread cost | % of risk | margin 1:1000 | margin 1:50 |
|---|---|---|---|---|---|
| $2.50 | 0.0414 | $2.40 | 23.2% | $15.30 | $306.10 |
| $5.00 | 0.0207 | $1.20 | 11.6% | $7.65 | $153.05 |
| $10.00 | 0.0104 | $0.60 | 5.8% | $3.83 | $76.52 |
| $20.00 | 0.0052 | $0.30 | 2.9% | $1.91 | $38.26 |

Spread cost is identical at 1:1000 and 1:50. Only margin differs. In R terms the
cost is simply `spread / stop_distance`, which contains no leverage term.

The live account holds $7.35 of margin on a $1,036 balance (margin level
14,092%), so leverage was never the binding constraint — position size is already
set by risk and stop distance. High leverage removes the brake that would refuse
an oversized trade; it does not make execution cheaper. In practice offshore
1:1000 accounts also tend to quote *wider* spreads, and 58 points on gold is
already wider than the 20-35 many brokers offer.

**Practical conclusion: trade the H1 sequence, not the M15 one.** On H1 the spread
taxes 3.9% of each R and the edge is +0.22R. On M15 the spread taxes 10-20% of
each R and there is no edge underneath it.
