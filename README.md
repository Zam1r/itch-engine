# itch-engine

A NASDAQ TotalView-ITCH 5.0 decoder and full-depth (L3) order book in C++20, with three studies built on it using real NASDAQ sample data.

## Summary

- **Speed and correctness.** The L3 book handles decode plus book update in 151 ns median (p99 805 ns) and 7.24M messages/s, 2.53× the throughput of a `std::map` baseline. Replaying both books side by side gives 0 mismatches in full-depth comparisons. Measured on the first 33.1M messages of 30 Jan 2019, one pinned core, median of 5 runs ([bench/RESULTS.md](bench/RESULTS.md)).
- **Predictability.** Level-1 queue imbalance predicts the direction of the next mid-price move. A logistic model fitted on the morning scores **63.5% out-of-sample accuracy** on the afternoon of 30 Jan 2019 (AUC 0.690, 15.3M test events), against 53.3% for a last-move rule and 50.4% for the majority class ([bench/IMBALANCE_STUDY.md](bench/IMBALANCE_STUDY.md)).
- **Taking liquidity loses after costs.** On four out-of-sample afternoons, trading the signal as a taker makes +0.60¢/share at the mid but **−1.02¢/share net** after crossing the spread and $0.003/share fees (5,734 round trips, −$5,872) ([bench/BACKTEST.md](bench/BACKTEST.md)).
- **Passive quoting also loses on held-out days.** Quoting at the touch, using the signal to choose the side, with an L3 queue-position model and settings chosen on two training days: **−0.12¢/share** with a $0.002/share rebate on five held-out days (−$2,823 at 100 µs latency), and −0.32¢/share without the rebate. A naive two-sided maker under the same model loses 0.50¢/share ([bench/MARKET_MAKING.md](bench/MARKET_MAKING.md)).
- **CME futures follow-up proposal.** A research proposal extending these passive-quoting findings to CME Globex index and Treasury futures (`ES`, `NQ`, `ZN`, `ZF`, `ZB`), using cross-contract cancel triggers and queue-preserving hysteresis ([docs/cme_futures_proposal.pdf](docs/cme_futures_proposal.pdf)).

![Queue imbalance and the next mid move](bench/imbalance/imbalance_deciles.png)

![Taker PnL against latency](bench/backtest/pnl_vs_latency.png)

![Held-out cumulative PnL of passive quoting](bench/mm/heldout_cum_pnl.png)

![Signal-skewed quoting against a naive maker](bench/mm/signal_vs_naive.png)

## How to run

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
./build/tests
pip install -r scripts/requirements.txt

./scripts/run_imbalance_study.sh
./scripts/get_more_days.sh
./scripts/run_backtest.sh
./scripts/run_mm.sh
```

Data: [NASDAQ TotalView-ITCH 5.0 sample files](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/). Data files are not committed.
