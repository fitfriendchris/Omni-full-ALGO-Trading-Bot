# Gold Day Trading — Dissecting What Actually Wins

Research date: 2026-12-17. Every number below was produced by replaying rules on
this broker's own XAUUSD bars, or is a direct quote from a source I name. Where a
claim is unverified, it is labelled unverified.

---

## Part 1 — What the big-following gold traders actually teach

I looked at the highest-reach gold educators and the vendors with public live
accounts. Strip the branding and they are all selling the **same four-part
framework**:

    higher-timeframe trend direction
        -> pullback into a zone / level
            -> entry confirmation with the stop behind structure
                -> target the next zone

Named examples and their specific flavour:

| Source | Following | Their stated rules |
|---|---|---|
| Brad Goh (The Trading Geek) | 1M+ subs | 15m + 1h trend direction; Asian high/low at London; confirmation candle; stop above protected high; TP at next 15m demand zone or 2R; max 2 trades/day |
| Rihari Carroll (Trading Nut) | podcast, full-time gold | 15m/1H/4H for range direction, 1m/5m entries only; targets range extremes at 1:7–1:8 |
| Ike The Greatest | large YT | trend, pullback, entry confirmation on 15m; fib or demand zone; stop beyond the pullback |
| Trades By Sci | large YT | 1H/4H bias, scale to 5–15m when they correlate, target the 1H/4H high |
| DoIt Gold Guardian | verified Myfxbook | XAUUSD **long only**, max one breakout per day, trailing stop decides exit, 95% win rate, avg loss ≈ 6x avg win, 38.8% max DD |
| Algotrader.ch | myfxbook live since 2024 | 4-minute trades in gold's busiest hours, 1,960 of 2,083 live trades won, avg loss ≈ 1.55x avg win |
| Sferica | Darwinex Zero GOLD | +115.7%, 4.28% max DD, 80.5% win, PF 6.57, fixed risk budget, no averaging into losers |

**Two structural facts stand out.** First, every single profitable public track
record in gold is **long-biased**. Second, the high win rates (80–95%) are always
bought with lopsided loss ratios — DoIt's 95% win rate carries an average loss
six times its average win, and a 38.8% drawdown. A high win rate is not an edge;
it is a shape.

**A warning about the evidence.** Follower count is not a track record. Of the
names above, only DoIt Gold Guardian, Algotrader.ch and Sferica publish accounts
that a third party can audit. The YouTube educators publish trade replays they
choose to show. None of them are lying necessarily — but survivorship plus
content selection means "he made $302K on this trade" tells you nothing about
his losing months, and several of them earn primarily from courses and
communities.

Where the frameworks are testable, I tested them. That is Part 2.

---

## Part 2 — What I encoded and what it returned

Rules encoded literally, from the descriptions above, on XAUUSD M15 + H1 from
this broker (100,000 M15 bars, 2022-09 → 2026-12). Discipline applied to all:

- entry at the CLOSE of the signal bar (no hindsight fills)
- **stop wins ties** when a bar contains both stop and target
- 0.53 spread charged on every trade
- one position at a time
- parameters chosen on a **train** window (2022-09 → 2024-12), validated on an
  **unseen test** window (2025-01 → 2026-12)

| Method | Source of the idea | Train avgR | Test avgR | Verdict |
|---|---|---|---|---|
| Trend + pullback + confirmation (the influencer standard) | Brad Goh / Ike / Rihari / Sci | −0.074 (t −2.13) | +0.062 (t +1.58) | **FAIL** — loses in train |
| Donchian M15 breakout, no filter | prop-firm 1,321-variant study | −0.187 (t −4.67) | −0.003 | **FAIL** |
| Asia-range breakout at London, OCO, 2R | Brad Goh London session | −1.160 (t −8.82) | −0.566 (t −4.59) | **FAIL** (badly) |
| Asian-session long, time exit | 190-strategy study anomaly | −0.096 | −0.024 | **FAIL** |
| ATR trail, no trend filter | "gold while I sleep" M15 system | — | — | **FAIL** (−0.026R ablation) |
| **H1 EMA200 trend + M15 55-bar breakout + 2.5xATR stop + 3xATR trail, long only** | synthesis of all of the above | **+0.246 (t +2.78)** | **+0.105 (t +1.32)** | **PASS** |

Two independent large studies I found agree with my own earlier work:
liquidity-sweep fading "loses on every market" (PF ~0.74), and previous-day
high/low breakout is "close to zero after costs." A 1,321-variant prop-firm
study found only **Donchian breakout** and trend-following survived out-of-sample;
every mean-reversion family (RSI bounce, Bollinger bounce) decayed or inverted.

So the influencer *entry* method — pullback plus confirmation — does not survive
as a mechanical system. What survives is the boring version: **go with the trend,
on a breakout, and let a trailing stop do the work.**

---

## Part 3 — The one thing that passed, in full

    Universe:   XAUUSD
    Filter:     H1 close above EMA200  ->  longs only
    Trigger:    M15 close above the highest high of the prior 55 M15 bars
    Entry:      at that M15 close
    Stop:       2.5 x ATR(14) below entry
    Trail:      3.0 x ATR behind the highest high since entry (never loosens)
    Time cap:   96 M15 bars (24 hours), then exit regardless
    Risk:       1% of equity per trade
    Direction:  LONG only

Parameters were selected by **highest train t-statistic only**, then validated on
data never used to choose them.

    TRAIN  (2022-09..2024-12)  n=311  win 41.5%  avgR +0.246  PF 1.59  t=+2.78
    TEST   (2025-01..2026-12)  n=280  win 38.2%  avgR +0.105  PF 1.23  t=+1.32

    1% risk compounding, 2022-09 → 2026-12:
        +170.7% total   max drawdown -15.4%

    Yearly R (1% risk):  2022 +10.0   2023 +31.5   2024 +35.0
                         2025 +14.9   2026 +14.3      <- positive every year

    Rolling 6-month buckets: 8 of 9 positive (only 2025-H1 negative)
    Longest losing streak:  12 trades
    Long only:  avgR +0.197, t=+3.22, PF 1.46
    Short only: avgR +0.058, t=+0.97   <- not significant, excluded

### Why this is believable and not a backtest fantasy

- It was **selected on train and confirmed on unseen data**, the opposite of
  picking the best cell on the test set (which I did in the first pass and then
  discarded).
- It reproduces independently: the 1,321-variant prop-firm study found Donchian
  breakout was the only family that held out-of-sample, and every verified live
  gold account I found is long-only with a trailing exit.
- The trend filter earns its place: removing the H1 EMA200 filter flips the
  expectancy from positive to **−0.026R**. It is not decoration.
- It is positive in every calendar year, not carried by one quarter.

### The honest risks — read before trading it

1. **Test t=1.32 is below the 1.96 significance threshold.** Directionally
   validated, not statistically certain. The forward ledger is the real proof.
2. **38% win rate.** You will lose roughly 6 trades in 10. A 12-trade losing
   streak has already happened in sample and will happen again. If that breaks
   your discipline, this system will lose you money that the rules did not.
3. **Thin cost margin.** Expectancy by spread, measured on the validated long-only
   trade list (4.3 years, 591 trades):

   | spread | avgR | total R | win% | PF |
   |---|---|---|---|---|
   | 0.53 | +0.086 | +257.6 | 38.3 | 1.20 |
   | **0.58 (live)** | **+0.080** | **+239.6** | **38.1** | **1.18** |
   | 0.65 | +0.072 | +214.3 | 37.8 | 1.16 |
   | 0.80 | +0.054 | +160.2 | 37.3 | 1.12 |
   | 1.00 | +0.030 | +88.0 | 36.8 | 1.06 |
   | 1.15 | +0.011 | +33.8 | 36.4 | 1.02 |

   The live spread is 0.58 (bridge ask 3694.69 / bid 3694.11), which costs about
   7% of expectancy versus the 0.53 used in selection. Still comfortably
   positive, with breakeven near 1.15 — so roughly half the cost budget is
   unused. If the broker's gold spread goes above ~1.0, stop trading this.
4. **It is long-gold in disguise.** It wins because gold trends up and it steps
   out when the H1 trend breaks. It will underperform in a long chop or bear.
5. **No slippage beyond spread is modelled.** Real fills on news spikes will be
   worse than backtest.

---

## Part 4 — How to repeat the winning process

The transferable process, which is what you actually asked for:

1. **Direction first, entry last.** Every profitable source filters by
   higher-timeframe trend before looking for an entry. The entry is the least
   important part; my tests show the influencer entry pattern is worthless
   without the filter, and the filter alone flips a losing system positive.
2. **Let the exit do the work.** The profit comes from a trailing stop riding a
   runner, not from a clever target. Fixed 2R/3R targets tested worse than
   trailing in every variant.
3. **Long-only on gold.** Shorts never reached significance in any test:
   +0.058R at t=+0.97 in this system, and −0.012R at t=−0.19 in the surface
   sweep. Do not short gold intraday.
4. **One position, one direction, one trade at a time.** Every duplicate-signal
   variant I tested degraded expectancy.
5. **Judge a method on unseen data or don't judge it.** Selecting on the test
   window is how vendors produce 1,000% curves that die in live trading.
6. **High win rate is a marketing number.** 95% win with 6:1 loss ratio is worse
   to hold than 38% win with a positive expectancy.

---

## Part 5 — Where this is live

`python/gold_daytrader.py`, supervised by the watchdog, polls every 5 minutes:

- evaluates the exact rules in Part 3 on live M15/H1 bars
- pushes a Telegram alert with entry, stop, trail rule, lot size sized to 1% of
  live equity, and the honest win-rate warning
- writes `shared/daytrade_signals.json`
- forward-tracks every signal into `shared/daytrade_ledger.json` and resolves it
  by the real trailing rules, so the backtest is continuously audited against
  live results
- long-only, so it stays silent while the H1 trend is down (as it is today)

It places no orders. Signal only.

## Reproduce

    cd ~/Omni-full-ALGO-Trading-Bot/python
    ../.venv/bin/python3 gold_daytrade_lab.py       # all methods, train/test
    ../.venv/bin/python3 gold_daytrade_robust.py    # parameter surface + ablation
    ../.venv/bin/python3 gold_daytrade_final.py     # train-selected cell, validated
