#!/usr/bin/env bash

set -euo pipefail
PY=${PY:-python3}
ARGS="--day 01302019:data/features"
for d in data/days/*/; do D=$(basename $d); [ -f $d/done ] && ARGS="$ARGS --day $D:${d}features"; done
$PY scripts/backtest.py $ARGS --out bench/backtest
$PY scripts/backtest_figures.py bench/backtest
