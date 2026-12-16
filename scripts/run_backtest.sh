#!/usr/bin/env bash
# Reproduces bench/BACKTEST.md (about 10 min on an 8-vCPU VM after the data is in place).
# Needs data/features from run_imbalance_study.sh and data/days/* from get_more_days.sh.
set -euo pipefail
PY=${PY:-python3}
ARGS="--day 01302019:data/features"
for d in data/days/*/; do D=$(basename $d); [ -f $d/done ] && ARGS="$ARGS --day $D:${d}features"; done
$PY scripts/backtest.py $ARGS --out bench/backtest
$PY scripts/backtest_figures.py bench/backtest
