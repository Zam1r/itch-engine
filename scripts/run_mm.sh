#!/usr/bin/env bash

set -euo pipefail
PY=${PY:-python3}
./scripts/get_mm_days.sh
$PY scripts/mm_backtest.py --test-days 07302019 08302019 10302019 12302019 01302020 --out bench/mm
$PY scripts/mm_figures.py bench/mm
