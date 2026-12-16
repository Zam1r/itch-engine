#!/usr/bin/env bash
# Reproduces bench/MARKET_MAKING.md: order-level event files for 7 NASDAQ sample days (downloads
# about 30 GB of gzip in total, deleted after replay), then the backtest (about 7 min on 8 vCPUs)
# and figures. Needs data/features and data/days/03272019/features (run_imbalance_study.sh,
# get_more_days.sh) for the model fit, and numpy/pandas/scikit-learn/matplotlib/numba.
set -euo pipefail
PY=${PY:-python3}
./scripts/get_mm_days.sh
$PY scripts/mm_backtest.py --test-days 07302019 08302019 10302019 12302019 01302020 --out bench/mm
$PY scripts/mm_figures.py bench/mm
