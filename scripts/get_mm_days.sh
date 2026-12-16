#!/usr/bin/env bash

set -uo pipefail
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build build -j --target itch_mm_events >/dev/null || exit 1
SYMS=$(tr -d ' \n' < data/symbols.txt)
mkdir -p data/mm/gz
for D in ${DAYS:-01302019 03272019 07302019 10302019 08302019 12302019 01302020}; do
  O=data/mm/$D; [ -f $O/done ] && continue; mkdir -p $O
  if [ "$D" = 01302019 ] && [ -f data/01302019.itch ]; then RAW=data/01302019.itch; KEEP=1
  else
    while [ ! -f data/mm/gz/$D.ok ]; do
      if ! pgrep -f "curl.*$D.NASDAQ" >/dev/null; then curl -fsSL -o data/mm/gz/$D.gz "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/$D.NASDAQ_ITCH50.gz" && touch data/mm/gz/$D.ok; else sleep 20; fi
    done
    RAW=data/mm/gz/$D.itch; KEEP=0; gzip -dc data/mm/gz/$D.gz > $RAW
  fi
  ./build/itch_mm_events $RAW --symbols "$SYMS" --out $O 2> $O/extract.log && date > $O/done
  [ $KEEP = 0 ] && rm -f $RAW data/mm/gz/$D.gz
  echo "$(date +%T) $D done"
done
