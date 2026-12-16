# Cost-aware backtest of the queue-imbalance signal

The [imbalance study](IMBALANCE_STUDY.md) showed that L1 queue imbalance predicts the direction of the next mid-price move out of sample (63.5% accuracy on 30 Jan 2019). This page asks whether that edge makes money once a strategy has to cross the spread, pay exchange fees and act with some latency. All numbers come from `scripts/run_backtest.sh` (`scripts/backtest.py`, `scripts/backtest_figures.py`); raw outputs are in [`bench/backtest/`](backtest/).

## Result

**It does not survive costs.** On four out-of-sample afternoons, the signal earns money at the mid, but less than the spread alone, and about as much as the exchange fee. No configuration tested made money after crossing the spread, even before fees and even when picked with hindsight on the afternoon: 0 of 336 strategy/latency combinations had positive after-spread PnL (317 of 336 had positive PnL at the mid).

Headline (taker, 0 µs latency, parameters chosen on the mornings, 4 afternoons pooled, 50 symbols):

- **5,734 round trips** of 100 shares (1.15M shares, $72.2M notional traded).
- **Gross PnL at the mid: +$3,438** (+0.60¢ per share). After crossing the spread at the quoted bid/ask: **−$2,432**. **Net of $0.003/share taker fees: −$5,872** (95% CI −$6,442 to −$5,301), −1.02¢ per share, −0.81 bp of notional. Hit rate 51.9% at the mid, 31.8% net.
- **Break-even:** the edge at the mid (0.60¢/share per round trip) is smaller than the spread paid (1.02¢) and no bigger than the fees alone (0.60¢). The strategy would only break even if the whole round trip cost at most about 0.6¢ per share, which is less than taker fees with zero spread. Latency makes it worse: the edge at the mid halves by about 500 µs (0.34¢) and is 0.27¢ at 1 ms.
- **Intraday Sharpe −254** (95% CI −285 to −225): per-minute net PnL over the 840 test minutes, annualised by √(252 × 390). With only four afternoons this is an extrapolation and mainly says the losses are steady, not that anything is precisely estimated. Every one of the four afternoons lost money.
- The passive variant (join the bid/ask, conservative fill, exit as a taker) loses less per share (−0.71¢) but fills only 145 times and is still negative (−$103, CI −$181 to −$23).

The pure "trade the next tick" version is worse: entering at p > 0.85 and exiting at the next mid change makes +0.36¢/share at the mid against −1.74¢/share net (32,112 trades, 0 µs). The predicted move is usually half a tick, and the taker pays a full spread for the round trip.

## Per afternoon (taker, 0 µs, p > 0.85, hold 60 s)

| date | symbols | test events | I1 accuracy | trades | PnL at mid | after spread | net | net ¢/share | intraday Sharpe [95% CI] |
|---|---|---|---|---|---|---|---|---|---|
| 2019-01-30 | 50 | 15,267,300 | 63.5% | 870 | $724 | −$192 | −$714 | −0.82 | −129 [−188, −77] |
| 2019-03-27 | 50 | 15,117,964 | 64.2% | 2,014 | $1,246 | −$803 | −$2,011 | −1.00 | −301 [−358, −254] |
| 2019-07-30 | 49 | 7,221,196 | 65.5% | 1,789 | $942 | −$868 | −$1,941 | −1.09 | −393 [−477, −336] |
| 2019-10-30 | 48 | 8,092,964 | 64.1% | 1,061 | $526 | −$569 | −$1,206 | −1.14 | −253 [−308, −217] |

The 30 Jan 2019 row is the same day, symbols, model and test split as the imbalance study.

## Selected strategies, all four afternoons pooled

| strategy | latency | chosen on morning | trades | PnL at mid | after spread | net (95% CI) | ¢/share: mid / net | net, bp of notional | hit rate (net) | intraday Sharpe [95% CI] |
|---|---|---|---|---|---|---|---|---|---|---|
| taker | 0 µs | p>0.85, hold_60s | 5,734 | $3,438 | −$2,432 | −$5,872 (−6,442, −5,301) | 0.60 / −1.02 | −0.81 | 31.8% | −254 [−285, −225] |
| taker | 10 µs | p>0.85, hold_60s | 5,734 | $3,354 | −$2,590 | −$6,030 (−6,658, −5,457) | 0.58 / −1.05 | −0.83 | 31.4% | −260 [−291, −229] |
| taker | 100 µs | p>0.85, hold_60s | 5,734 | $2,710 | −$3,495 | −$6,935 (−7,565, −6,341) | 0.47 / −1.21 | −0.96 | 28.9% | −293 [−326, −264] |
| taker | 1000 µs | p>0.85, hold_60s | 5,734 | $1,524 | −$4,522 | −$7,962 (−8,615, −7,337) | 0.27 / −1.39 | −1.10 | 26.4% | −329 [−366, −297] |
| maker | 0 µs | p>0.85, hold_60s, life 100ms | 145 | $65 | −$89 | −$103 (−181, −23) | 0.45 / −0.71 | −0.63 | 33.8% | −25 [−41, −4] |
| maker | 10 µs | p>0.85, hold_60s, life 100ms | 145 | $65 | −$89 | −$103 (−190, −21) | 0.45 / −0.71 | −0.63 | 33.8% | −25 [−43, −5] |
| maker | 100 µs | p>0.85, hold_60s, life 100ms | 145 | $65 | −$89 | −$103 (−185, −24) | 0.45 / −0.71 | −0.63 | 33.8% | −25 [−42, −5] |
| maker | 1000 µs | p>0.85, hold_60s, life 100ms | 145 | $64 | −$92 | −$106 (−191, −27) | 0.44 / −0.73 | −0.64 | 33.8% | −26 [−43, −7] |

![cumulative PnL](backtest/cum_pnl.png)

## Latency (taker, p > 0.85, hold 60 s, 4 afternoons)

| latency (µs) | 0 | 1 | 5 | 10 | 50 | 100 | 250 | 500 | 1000 | 5000 |
|---|---|---|---|---|---|---|---|---|---|---|
| at mid (¢/share) | 0.60 | 0.60 | 0.59 | 0.58 | 0.52 | 0.47 | 0.42 | 0.34 | 0.27 | 0.21 |
| after spread (¢/share) | −0.42 | −0.43 | −0.44 | −0.45 | −0.56 | −0.61 | −0.66 | −0.73 | −0.79 | −0.84 |
| net (¢/share) | −1.02 | −1.03 | −1.04 | −1.05 | −1.16 | −1.21 | −1.26 | −1.33 | −1.39 | −1.44 |

![PnL vs latency](backtest/pnl_vs_latency.png)

## Method

- **Data:** NASDAQ TotalView-ITCH 5.0 sample days 30 Jan, 27 Mar, 30 Jul and 30 Oct 2019 (all the 2019 sample days apart from 30 Aug and 30 Dec), each replayed in full through `FastBook` by `itch_features`. The symbols are the 50 chosen for the original study on 30 Jan; on later days, symbols that no longer traded (VXXB, AABA) or had too few events are dropped (49 and 48 symbols on the last two days).
- **Signal:** exactly the study's model: per symbol and per day, a logistic regression on L1 imbalance I = (Qb − Qa)/(Qb + Qa), fitted on 09:30–12:30 ET only. Out-of-sample accuracy on the four afternoons: 63.5%, 64.2%, 65.5%, 64.1%.
- **Trading window:** 12:30–16:00 ET only. No new entries in the last minute, and every position is closed by 16:00 (flat at the close).
- **Taker strategy:** at any top-of-book update, if the model's P(up) > θ buy 100 shares, if P(up) < 1 − θ sell 100. At most one position per symbol (±100 shares). The fill is at the ask (buy) or bid (sell) of the book in force *latency* µs after the decision. Exit is a taker order at the opposite touch, either at the first mid change after entry or after a fixed hold of 1 s, 10 s or 60 s, again filled after the same latency.
- **Maker variant:** post a limit order at the same-side touch, live for 100 ms or 1 s (cancels also take *latency* to land). Queue position is not modelled directly, so a fill is counted only when the opposite touch reaches our price (for a bid: the ask comes down to it). Under price-time priority that can only happen once every order at our price, ours at the back included, has been executed. So it is a conservative fill rule. Exit as above, as a taker.
- **Costs:** half-spread each way is paid implicitly by filling at the actual quotes. Taker fee $0.0030/share per side (NASDAQ's standard remove-liquidity fee), maker rebate $0.0020/share (a lower-tier add-liquidity credit). SEC fees and FINRA TAF on sales are not included (around $0.0001/share at these prices).
- **No look-ahead in selection:** θ ∈ {0.55, …, 0.85}, exit rule and maker order life are chosen at each latency by total morning net PnL across the four days, and only then run on the afternoons. Every morning configuration also lost money, so the selection lands on the strictest threshold (fewest trades). The full grid, morning and afternoon, is in [`backtest/grid.csv`](backtest/grid.csv).
- **Uncertainty:** moving-block bootstrap over minutes (5-minute blocks, 2,000 resamples) for total net PnL and for the intraday Sharpe.

## Caveats

- **Fills are, if anything, optimistic for the taker.** The full 100 shares are assumed to fill at the touch, but at 0 µs the touch held fewer than 100 shares on 36% of entries, so some of those would walk the book. Market impact and the effect of our own orders on the book are ignored.
- NASDAQ's own book only, not the consolidated NBBO. Hidden and midpoint liquidity are not seen, and no other venue or routing is modelled.
- Latency is applied as a pure delay between the observed book state and the fill. There is no queueing at the exchange gateway and no jitter.
- Four days is a small sample. The losses are consistent across days and minutes, so the conclusion does not hinge on it, but any positive variant found this way would need many more days.
- The maker variant here is deliberately simple. A two-sided passive strategy that uses the imbalance to skew its quotes, with exact L3 queue tracking and a train/held-out split, is in [MARKET_MAKING.md](MARKET_MAKING.md). It also loses money out of sample.
