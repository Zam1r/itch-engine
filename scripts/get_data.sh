#!/usr/bin/env bash

set -euo pipefail
DATE=${DATE:-01302019}
SLICE_BYTES=${SLICE_BYTES:-419430400}
OUT=${OUT:-data}
mkdir -p "$OUT"
URL="https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/${DATE}.NASDAQ_ITCH50.gz"
if [ "$SLICE_BYTES" = 0 ]; then curl -fL -o "$OUT/$DATE.gz" "$URL"
else curl -fL -r 0-$((SLICE_BYTES-1)) -o "$OUT/$DATE.gz" "$URL"; fi
zcat "$OUT/$DATE.gz" 2>/dev/null > "$OUT/$DATE.itch" || true
ls -l "$OUT"
