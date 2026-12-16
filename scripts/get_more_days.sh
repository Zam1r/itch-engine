#!/usr/bin/env bash
# Downloads three more NASDAQ ITCH 5.0 sample days (about 4-6 GB gzip each), replays each through
# itch_features for the same 50 symbols as the 30 Jan 2019 study (data/symbols.txt), keeps only the
# top-of-book event files (data/days/<DATE>/features) and deletes the raw files afterwards.
set -euo pipefail
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build build -j --target itch_features
SYMS=$(tr -d ' \n' < data/symbols.txt)
for D in ${DAYS:-03272019 07302019 10302019}; do
  O=data/days/$D; mkdir -p $O/features; [ -f $O/done ] && continue
  curl -fsSL -o $O/$D.gz "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/$D.NASDAQ_ITCH50.gz"
  gzip -dc $O/$D.gz > $O/$D.itch && rm -f $O/$D.gz
  ./build/itch_features $O/$D.itch --symbols "$SYMS" --out $O/features 2> $O/extract.log
  rm -f $O/$D.itch; date > $O/done
done
