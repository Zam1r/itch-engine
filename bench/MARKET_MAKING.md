# Passive quoting with the imbalance signal (market-making backtest)

The [taker backtest](BACKTEST.md) showed that the queue-imbalance edge (about 0.6¢/share at the mid) is smaller than the spread a taker pays. This page tests the obvious fix: quote passively, earn the half-spread and the rebate instead of paying them, and use the signal to decide which side to quote. Queue position is modelled from NASDAQ's order-level (L3) data. Everything is produced by `scripts/run_mm.sh` (`itch_mm_events`, `scripts/mm_backtest.py`, `scripts/mm_figures.py`); outputs are in [`bench/mm/`](mm/).

## Result

**Still negative out of sample, with and without the rebate.** The signal does a lot of work: it cuts the naive maker's losses from −0.50¢ to −0.12¢ per share and trades about 55 times less. But on the five held-out days the setting chosen on the training days loses money at every latency tested.

Headline (held-out days, 100 µs latency, settings chosen on the training days only):

- **Net −$2,823 with a $0.002/share rebate** (95% CI −$4,517 to −$1,091), −0.12¢/share. **Net −$7,596 with no rebate** (CI −$9,576 to −$5,394), −0.32¢/share. These come from 23,865 passive fills (2.39M shares) and 80 taker exits.
- **Where it goes:** +0.44¢ per passive share of half-spread and +0.20¢ of rebate, against −0.75¢ of adverse selection (inventory marked to the mid after fills; the 1 s markout alone is −0.71¢).
- **Naive two-sided maker** (same queue model, no signal, its own settings also chosen on training): **−$660,838 with rebate, −$923,890 without**, or −0.50¢/share on 131.5M shares. Being filled at the back of the queue without a signal is heavily adversely selected, with a 1 s markout of −0.94¢/share.
- **Break-even:** the signal strategy would need a rebate of about **$0.0032/share** at 100 µs ($0.0031 at 0 µs, $0.0046 at 1 ms), against the $0.002 assumed. That is close to the $0.0030/share access-fee cap, which is about where the best rebate tiers sit, so it would need top-tier rebates and lower latency at the same time. The naive maker would need $0.0070.
- **Sharpe** (net with rebate, per-minute PnL over 1,950 held-out minutes): **−0.102 per minute** (95% CI −0.145 to −0.044), which is **−32 annualised** by √(252 × 390) (CI −46 to −14). The annualised number is inflated by that scaling and rests on five days, so read it only as "consistently negative". Without the rebate: −0.234 per minute (−73 annualised).
- Per day with the rebate: four of the five held-out days lose money; 30 Dec 2019 makes +$59.

## Out-of-sample design

- **Training days:** 30 Jan 2019 and 27 Mar 2019. The signal model (a per-symbol logistic on L1 imbalance, as in the study) is fitted on the training days' mornings (09:30–12:30 ET, both days pooled) and then frozen. All strategy settings are chosen on the training days' afternoons (12:30–16:00).
- **Held-out days:** 30 Jul 2019, 30 Aug 2019, 30 Oct 2019, 30 Dec 2019 and 30 Jan 2020, all 09:30–16:00 ET. They are never used for any choice. Each was downloaded from NASDAQ's sample-file site and replayed in full (the last three were added for this test).
- **Symbols:** the 50 from the original study, chosen on 30 Jan 2019. A symbol is skipped on a day where it did not trade (VXXB, AABA on later days).
- **Selection:** for each latency, and separately for the signal and naive families, pick the setting with the highest training net PnL (with the rebate). The grid for the signal strategy is threshold θ ∈ {0.55, 0.6, 0.7, 0.8}, neutral behaviour (quote both sides / neither), inventory limit ±100 or ±200 shares, and taker timeout 5, 30, 120 or 600 s: 64 settings. The naive maker grid is inventory limit × timeout: 8 settings. 45 of the 256 signal setting/latency pairs were positive on training; none of the naive ones were.
- The headline latency (100 µs) was fixed before the held-out run. All four latencies are reported.

## Strategy

Per symbol, orders of 100 shares at the best bid and/or ask, with an inventory limit.

- **Signal state:** +1 if the model's P(next mid move up) > θ, −1 if it is below 1 − θ, else 0.
- **Bid:** quoted if inventory is below the limit and either the signal is +1, or the signal is neutral and the variant quotes both sides when neutral (or we are short and the bid reduces inventory). The bid is pulled when the signal turns −1, even if it was reducing a short. The ask works the same way in reverse. The naive maker always quotes both sides.
- **Re-quoting:** a quote that is no longer at the touch because the touch improved is cancelled and re-posted at the new touch once the cancel has landed.
- **Exits:** inventory is worked off passively by the opposite quote. As a fallback it is closed with a taker order after the timeout, and always at 15:59:50. No new inventory-increasing quotes after 15:59:00. Flat at the close.

## Queue-position model (conservative)

`itch_mm_events` replays each day through `FastBook` and writes every execution, cancel, delete and replace of the tracked symbols, with the priority time of the order hit and the top of book after the message.

- An order decided at time *t* reaches the book at *t* + latency. If the touch on its side has moved off the order's price by then, the order is dropped. Otherwise it joins the **back** of the queue: shares ahead = all displayed shares at that price at arrival.
- Executions and cancels of orders with priority time at or before our arrival reduce the shares ahead. This is exact, order by order, from ITCH; no pro-rata assumption is needed. Replaces lose priority, as on NASDAQ.
- We are filled only when one of these happens: an order queued behind us is executed (price-time priority means we were hit first); an execution happens with nothing left ahead; an execution on our side prints at a worse price than ours; or the opposite touch reaches our price.
- Cancels take effect at decision + latency, and fills in between count. Taker exits fill at the opposite touch in force at decision + latency and pay $0.003/share.
- Passive fills earn $0.002/share (assumed; NASDAQ's tiers vary, so zero is also shown). PnL is marked to the mid throughout, so adverse selection is charged naturally.

## Results

### Chosen settings, all latencies (held-out days)

| strategy | latency | setting chosen on training days | training net (rebate) | held-out net, rebate (95% CI) | held-out net, no rebate (95% CI) | ¢/share, rebate / none | passive shares | break-even rebate |
|---|---|---|---|---|---|---|---|---|
| signal | 0 µs | p>0.6, neutral none, ±200, timeout 600 s | $2,657 | −$5,273 (−$8,695, −$536) | −$15,094 (−$18,842, −$9,703) | −0.11 / −0.30 | 4,910,400 | $0.0031 |
| signal | 10 µs | p>0.6, neutral none, ±200, timeout 600 s | $1,372 | −$12,372 (−$16,592, −$6,979) | −$25,128 (−$30,381, −$18,710) | −0.19 / −0.39 | 6,378,000 | $0.0039 |
| signal | 100 µs | p>0.7, neutral none, ±200, timeout 600 s | $336 | −$2,823 (−$4,517, −$1,091) | −$7,596 (−$9,576, −$5,394) | −0.12 / −0.32 | 2,386,500 | $0.0032 |
| signal | 1000 µs | p>0.8, neutral none, ±200, timeout 600 s | $62 | −$1,815 (−$2,520, −$1,156) | −$3,237 (−$4,057, −$2,353) | −0.26 / −0.46 | 710,800 | $0.0046 |
| naive | 0 µs | both sides, ±100, timeout 600 s | −$161,468 | −$791,943 (−$863,067, −$707,191) | −$1,101,322 (−$1,191,249, −$1,003,003) | −0.51 / −0.71 | 154,689,394 | $0.0071 |
| naive | 10 µs | both sides, ±100, timeout 600 s | −$154,043 | −$752,299 (−$819,565, −$672,995) | −$1,044,896 (−$1,125,765, −$947,014) | −0.51 / −0.71 | 146,298,206 | $0.0071 |
| naive | 100 µs | both sides, ±100, timeout 600 s | −$140,936 | −$660,838 (−$721,469, −$594,163) | −$923,890 (−$1,001,270, −$845,898) | −0.50 / −0.70 | 131,526,200 | $0.0070 |
| naive | 1000 µs | both sides, ±100, timeout 600 s | −$127,876 | −$593,457 (−$647,110, −$531,094) | −$828,144 (−$894,514, −$751,169) | −0.51 / −0.71 | 117,343,200 | $0.0071 |

### Per held-out day (100 µs)

| held-out day | signal: net, rebate | signal: net, no rebate | signal: passive shares | naive: net, rebate | naive: net, no rebate |
|---|---|---|---|---|---|
| 2019-07-30 | −$211 | −$737 | 263,300 | −$101,910 | −$142,482 |
| 2019-08-30 | −$48 | −$724 | 337,900 | −$107,619 | −$159,816 |
| 2019-10-30 | −$830 | −$1,940 | 555,100 | −$106,677 | −$150,739 |
| 2019-12-30 | $59 | −$789 | 424,200 | −$105,333 | −$150,244 |
| 2020-01-30 | −$1,794 | −$3,406 | 806,000 | −$239,298 | −$320,609 |

### Detail (held-out days, 100 µs)

| held-out, 100 µs | signal-skewed | naive two-sided |
|---|---|---|
| Passive fills (orders) / shares | 23,865 / 2,386,500 | 1,315,262 / 131,526,200 |
| Orders that reached the book / dropped on arrival | 5,796,642 / 287,878 | 3,059,404 / 360,693 |
| Fill rate (fills per order that reached the book) | 0.4% | 43.0% |
| Taker exits / shares | 80 / 9,500 | 44 / 4,400 |
| Half-spread captured at fill (vs mid) | $10,398 (0.44¢ per passive share) | $439,028 (0.33¢ per passive share) |
| Rebates at 0.002 USD/share | $4,773 | $263,052 |
| Inventory PnL (mark-to-mid after fills: adverse selection) | −$17,917 | −$1,362,883 |
| 1 s markout of passive fills | −$16,863 (−0.71¢ per passive share) | −$1,230,472 (−0.94¢ per passive share) |
| Taker crossing / taker fees | −$48 / −$28 | −$22 / −$13 |
| Gross (before fees and rebates) | −$7,567 | −$923,877 |
| **Net, with rebate** | **−$2,823** (−0.12¢/share) | **−$660,838** (−0.50¢/share) |
| **Net, no rebate** | **−$7,596** (−0.32¢/share) | **−$923,890** (−0.70¢/share) |
| Mean abs. inventory per symbol / time with inventory / max | 5.6 sh / 4.9% / 200 sh | 65.7 sh / 65.7% / 100 sh |
| Sharpe per minute, rebate [95% CI] | −0.102 [−0.145, −0.044] | −0.822 [−0.984, −0.740] |
| Sharpe annualised ×√(252·390), rebate [95% CI] | −32.1 [−45.6, −13.9] | −257.6 [−308.5, −232.1] |
| Sharpe per minute, no rebate [95% CI] | −0.234 [−0.272, −0.195] | −0.952 [−1.152, −0.846] |
| Sharpe annualised, no rebate [95% CI] | −73.4 [−85.1, −61.1] | −298.3 [−361.0, −265.2] |
| Break-even rebate (per share) | $0.0032 | $0.0070 |

![held-out cumulative PnL](mm/heldout_cum_pnl.png)

![signal vs naive](mm/signal_vs_naive.png)

### Hindsight check (not a result)

Choosing the best signal setting on the held-out days themselves gives +$2,223 with the rebate (θ = 0.7, neutral none, ±200, 600 s, 0 µs) but −$792 without it. 8 of 256 signal setting/latency pairs are positive on the held-out days with the rebate, and 0 without it. No naive setting is positive. Even with hindsight, nothing makes money without a rebate. The full held-out grid is in [`mm/test_grid_hindsight_only.csv`](mm/test_grid_hindsight_only.csv) and was not used for any choice.

## Caveats

- **Our orders are phantoms.** They do not change the book or displace anyone, so other participants behave as they did historically. The naive maker's fill volume (about 26M shares a day across 50 symbols) is far more than a real new entrant at the back of the queue would get. The signal strategy's volume is smaller (about 0.5M shares a day).
- Only displayed NASDAQ liquidity is seen. Hidden and midpoint orders, other venues, the consolidated NBBO and routing are not modelled. Executions against hidden orders (ITCH 'P' messages) are ignored for queue purposes.
- Latency is a fixed delay on both order entry and cancels, with no jitter or gateway queueing. An order whose price is no longer at the touch on arrival is dropped rather than re-priced.
- Fill rate for the signal strategy is low (0.4% of orders that reach the book) because it re-posts often as the touch and the signal change. In a real system, that message traffic would count against order-to-trade limits.
- Seven days in total (two for training, five held out). The held-out losses are consistent across days and minutes, but small positive variants (like the hindsight one) would need many more days to tell apart from noise.
