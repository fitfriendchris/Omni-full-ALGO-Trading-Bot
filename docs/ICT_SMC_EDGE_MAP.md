# ICT / SMC Concept Map — Measured Verdicts on XAUUSD

Every row below was tested against this broker's own MT5 bars (MidasFX-Live),
not against theory, YouTube, or vendor claims. If a concept is marked REJECTED
it means it lost money or was statistically indistinguishable from zero after
costs — not that it is philosophically wrong.

Data used: XAUUSD H1 20,000 bars (2023-07-26 → 2026-12-17, 878 days) and D1
2,000 bars (~8 years). Spread charged at 0.53 pts on every trade. Intrabar
resolution is **pessimistic: when a bar contains both the stop and the target,
the stop is assumed hit first**. Entry is at the signal bar's close (no
hindsight fills).

Harness sanity check: a random-entry control run produced avgR −0.041 against a
theoretical −0.048, confirming the harness is not pessimistically biased.

---

## 1. Verdict table

| Concept | ICT/SMC term | Tested as | n | Win% | avg R | PF | t | Verdict |
|---|---|---|---|---|---|---|---|---|
| Liquidity sweep reversal (2:1) | sweep of PDH/PDL, "turtle soup" | sweep then reversal trade | 598 | 52.0 | −0.078 | 0.84 | −1.93 | REJECTED |
| Liquidity sweep reversal (1:1) | same | 1:1 target | 598 | 61.9 | −0.032 | 0.90 | −1.09 | REJECTED (~zero) |
| Liquidity sweep reversal (4:1) | same | 4:1 target | 598 | 39.6 | −0.083 | 0.87 | −1.50 | REJECTED |
| Sweep → opposite level | dealing range | target far side | 598 | 29.9 | −0.086 | 0.88 | −1.23 | REJECTED |
| Sweep, time exit 6 bars | — | no fixed target | 598 | 46.7 | −0.044 | 0.87 | −1.34 | REJECTED |
| Sweep, time exit 12 bars | — | no fixed target | 598 | 45.8 | −0.027 | 0.94 | −0.62 | REJECTED |
| Fair value gap retrace | FVG / imbalance | retrace into gap, 2:1 | 2281 | 29.9 | −1.244 | 0.27 | −12.44 | REJECTED (badly) |
| NY range breakout | session range / killzone break | 1:1 | 759 | 20.7 | −0.700 | 0.54 | −3.97 | REJECTED |
| EMA50 pullback | trend continuation | 2:1 | 3630 | 38.6 | −0.053 | 0.91 | −2.54 | REJECTED |
| Breakout continuation | displacement follow-through | — | — | — | −0.298 | — | −8.21 | REJECTED |
| Prev-day high/low as levels | PDH / PDL | plotted as context | — | — | — | — | — | CONTEXT ONLY |
| D1 time-series momentum | (not an ICT concept) | 60d lookback / 5d hold, ATR stop | 276 | 58.2 | +0.34 | 1.32 | +3.49 | **VALIDATED** |

Notes on the numbers above:

- The PDHL sweep appears in two places with different magnitudes because they
  are different runs on different sample lengths (H1-only 20k bars here vs the
  M15-resolved test). Both are negative; neither is a tradeable edge.
- An early screen reported PDHL sweep at **+0.392R, t=+8.29**. That result was
  an artifact of *optimistic* intrabar ordering (assuming the take-profit filled
  before the stop when both were inside one bar). Resolving the same signals on
  M15 bars, where the fill order is actually observable, collapsed it to
  **+0.005R, t=+0.18 — exactly zero**. The positive number was never real.
- FVG retrace is the single worst concept tested. Its −1.244R is largely a
  structural artifact (wide gaps imply wide stops and small targets on this
  feed) but the direction is unambiguous: it does not pay.

---

## 2. What actually survived

One thing: **D1 time-series momentum on gold.**

    Rule: at each daily close, compare close today to close 60 days ago.
          If higher -> be long. If lower -> stand aside (do not short).
          Stop: 2.0 x ATR(14). Exit: time exit after 5 days, or stop.
          Risk: 1% of live equity per trade.

    Non-overlapping trades:      n=276   win 58.2%   t=+3.49
    CAGR at 1% risk:             +5.4%
    Max drawdown:                6.7%
    Sharpe:                      1.18
    Positive years:              6 of 8
    Parameter plateau:           positive for lookbacks 30-180d and holds 3-20d

### Why long-only, and not long/short

Measured separately (overlapping daily observations):

    LONG leg:   n=1298  win 58.2%  mean +8.02 pts/trade  t=+3.49  6/8 yrs positive
    SHORT leg:  n= 637  win 45.8%  mean -1.53 pts/trade  t=-0.52  1/8 yrs positive
    Combined:   n=1935  win 54.1%  mean +4.88 pts/trade  t=+2.68

The short leg **loses money and has no statistical significance**. The entire
combined result is carried by the long side. Therefore the engine is long-only
and stands aside when momentum is down. Standing aside is the trade.

### The honest caveat — read this

This edge is real but small, and it is not what most people mean by "an edge":

- At 1% risk it returns ~5.4%/yr versus **14.4%/yr for simply buying and holding
  gold** over the same period. It wins on drawdown (6.7% vs 34.7%) and Sharpe,
  not on absolute return. It is a risk-management filter, not a money printer.
- **~74% of total profit came from 2025 alone.** Remove 2025 and the edge is
  thin. It is not evenly distributed across time.
- Much of it is gold's secular uptrend, not timing skill. The long-only variant
  proves this: it is essentially "own gold, but step out when the 60-day trend
  turns down."
- 2026 is currently negative for the long-only leg (-1328 pts) because gold has
  rolled over — which is exactly why the engine says STAND ASIDE right now.

Anyone selling you a version of this with a 90% win rate or a 4-figure return
is measuring optimistic fills, ignoring spread, or curve-fitting.

---

## 3. Dead ends worth recording so nobody re-tests them

Also tested and rejected: RSI(2) mean reversion, MA200 trend filter, Asian-range
breakout, ATR compression breakout, day-of-week drift, London→NY session
persistence, and hour-of-day drift. Hour-of-day drift is statistically present
in raw prices but is fully erased by the 0.53 spread at any tradeable frequency.

---

## 4. How to verify any of this yourself

    cd ~/Omni-full-ALGO-Trading-Bot/python

    ../.venv/bin/python3 research_ict.py        # ICT/SMC concept screen (table above)
    ../.venv/bin/python3 controls.py            # proves the harness is unbiased
    ../.venv/bin/python3 resolve_m15.py         # PDHL resolved on M15 fills
    ../.venv/bin/python3 seasonality.py         # hour-of-day + first momentum screen
    ../.venv/bin/python3 momentum_grid.py       # momentum parameter plateau
    ../.venv/bin/python3 practical_backtest.py  # equity curve, long-only decomposition

## 5. What is running live

`python/edge_engine.py`, supervised by the watchdog, polls every 5 minutes and:

1. Emits the validated momentum signal to Telegram and `shared/edge_signals.json`
   when the trend is up.
2. Sends one daily briefing with bias, stance, and live equity.
3. Publishes PDH/PDL levels **explicitly labelled as having no measured edge** —
   as context for discretionary reading, never as a system to follow.
4. Forward-tracks every signal it emits into `shared/edge_ledger.json` so the
   claimed statistics are continuously checked against live results rather than
   taken on faith.

It places no orders. Signal only.
