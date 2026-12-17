# High-Win-Rate System — What 80% Actually Costs

Real XAUUSD data from this broker, no inflating, no curve-fitting tricks. The
short version: **an 80.9% win rate with genuinely positive expectancy exists and
is now running live — but it earns ~3%/yr at 1% risk and only started working in
2024.** That is the honest trade-off, and it is documented below in full.

Reproduce:

    cd ~/Omni-full-ALGO-Trading-Bot/python
    ../.venv/bin/python3 hwr_search.py H1 H4      # 1,632 configs, strict filter
    ../.venv/bin/python3 hwr_frontier.py H1 H4    # 5,121 configs, map the frontier
    ../.venv/bin/python3 hwr_partial.py           # scaled-out exits
    ../.venv/bin/python3 hwr_validate.py          # stress the finalists

---

## Part 1 — Why an 80% win rate on its own means nothing

Breakeven win rate is `1/(1 + target/stop)`:

| target:stop | breakeven win rate |
|---|---|
| 0.25 : 1 | 80.0% |
| 0.50 : 1 | 66.7% |
| 1.00 : 1 | 50.0% |

So a 95% win rate is trivially manufactured by setting a tiny target and a huge
stop. DoIt Gold Guardian, the verified account quoted at 95% wins, carries an
average loss **six times** its average win and a 38.8% drawdown. The win rate is
a shape, not an edge.

The only question that matters: **at a high win rate, is there still money left
after the spread?**

## Part 2 — The frontier, measured on 5,121 configurations

Every configuration's expectancy, grouped by realised win rate:

| win rate band | configs | median avgR | best avgR | % with positive expectancy |
|---|---|---|---|---|
| 0-39% | 564 | −0.135 | +0.381 | 4.3% |
| 40-49% | 637 | −0.128 | +0.345 | 6.4% |
| 50-59% | 1,069 | −0.125 | +0.334 | 5.4% |
| 60-69% | 1,154 | −0.090 | +0.224 | 9.8% |
| 70-79% | 1,138 | −0.070 | +0.089 | 5.7% |
| **80-100%** | **559** | **−0.044** | **+0.049** | **1.8%** |

This is the central finding. **As win rate rises, median expectancy gets worse,
and the share of profitable configurations collapses.** In the 80%+ band only
1.8% of 559 configurations made any money at all, and the best of them managed
+0.049R over ~9 trades a year.

So the naive path to 80% — tight target, wide stop — is a dead end. That is not
an opinion; it is 5,121 measurements.

## Part 3 — The construction that does work: scale out

Instead of choosing between a high win rate and real expectancy, take most of the
position off at a near target and let the rest run behind a breakeven stop:

    Entry        : H1 close at least 1.5 x ATR below the EMA50
    Trend filter : H1 close above EMA200  (LONG ONLY)
    Initial stop : 3.0 x ATR below entry
    Target 1     : 0.75 x ATR above entry -> close 70% here
    Then         : move the remaining 30% stop to BREAKEVEN
    Time cap     : 200 H1 bars (~8 days)

### Measured result

    trades       141 over 6 years (23.5 per year)
    win rate     80.9%
    expectancy   +0.128R per trade
    profit factor 1.64
    train (<=2024-12)  avgR +0.063   t +0.62
    test  (>=2025-01)  avgR +0.239   t +1.70
    1% risk compounding: +18.9% total, max drawdown -6.2%
    yearly R: 2021 -0.8 | 2022 -2.3 | 2023 +1.2 | 2024 +7.6 | 2025 +8.7 | 2026 +3.8

### Robustness

Parameter neighbourhood — every cell profitable, so it is a plateau not a spike:

| | sl 2.0 | sl 2.5 | sl 3.0 | sl 3.5 |
|---|---|---|---|---|
| tp1 0.50 | +0.153 (80%) | +0.111 (82%) | +0.102 (86%) | +0.081 (87%) |
| tp1 0.75 | +0.192 (74%) | +0.142 (77%) | **+0.128 (81%)** | +0.106 (83%) |
| tp1 1.00 | +0.187 (70%) | +0.130 (72%) | +0.117 (76%) | +0.084 (78%) |

Spread sensitivity — degrades gracefully, does not die:

| spread | win% | avgR | PF |
|---|---|---|---|
| 0.30 | 80.9 | +0.143 | 1.73 |
| **0.58 (live)** | **80.9** | **+0.128** | **1.64** |
| 0.80 | 80.9 | +0.116 | 1.57 |
| 1.20 | 79.4 | +0.094 | 1.45 |
| 1.80 | 78.7 | +0.060 | 1.28 |

Higher-win variant (tp1 0.50, 86.0% win): avgR +0.102, PF 1.70, maxDD -5.1%,
train t +1.02, test t +1.05. Slightly higher win rate, slightly less money.

## Part 4 — What the 80.9% is actually made of

This must be understood before trading it:

    median WIN  +0.150R
    median LOSS -1.10R

The win rate is manufactured. Banking 70% at a tight target and moving the stop
to breakeven means most trades cannot lose once they reach target 1. The rare
losses are full-size. **You win small and often, and lose big and rarely.** That
is the profile a 95%-win-rate vendor never shows you.

If a string of those -1.10R losses arrives early, the account feels broken even
while the maths is intact.

## Part 5 — Honest weaknesses

1. **Not statistically proven.** Overall t = 1.55, train t = 0.62. Directionally
   positive, below the 1.96 bar.
2. **2021-2023 were flat-to-negative.** Nearly all profit came from 2024-2026,
   which is gold's bull run. This is a gold-uptrend harvester, not an all-weather
   system. Expect it to go quiet when gold stops trending up.
3. **~23 trades a year.** The forward ledger needs years, not weeks, to confirm.
4. **~3%/yr at 1% risk.** Real, repeatable, and small. It is not a path to
   doubling an account quickly, and anyone who says otherwise is selling
   something.

## Part 6 — Live

`python/high_winrate_engine.py`, supervised by the watchdog, polls every 5
minutes on H1:

- alerts the entry, the TP1 price where 70% comes off, the breakeven instruction,
  the initial stop, and a lot size sized to 1% of live equity
- writes `shared/hwr_signals.json`
- forward-tracks every signal in `shared/hwr_ledger.json`, replayed with the real
  scale-out plan, so the backtest is audited against live results
- alerts only on setups formed in the last 2 bars

Signal only; never places orders.

## Part 7 — The bug I caught in my own backtest

The first scaled-out run produced 80-86% win rates at +0.23R with profit factors
of 5-10. It was wrong. `resolve_partial` treated a stop-out as losing only the
`(1-frac)` remainder of the position, as though the portion reserved for the
runner carried no exposure. The whole position is open from entry, so a stop
before TP1 loses the full 1R.

Fixing it dropped expectancy from +0.23R to +0.13R and profit factor from 6.11 to
1.64. The numbers above are the corrected ones. Any high-win-rate result that
looks too clean is probably this bug.
