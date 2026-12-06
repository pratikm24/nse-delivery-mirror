#!/bin/bash
# Fetches the latest "FnO RS" Pine script (built weekly by the GitHub job) and copies it to your clipboard.
# Usage:  bash get_fno_rs.sh        (run after Friday ~7:30 PM IST, or any time on Saturday/Sunday)
# It also saves a copy to ~/Downloads/FnO_RS.pine. Nothing else on your Mac is touched.
set -u
URL="https://raw.githubusercontent.com/pratikm24/nse-delivery-mirror/main/fno-rs/FnO_RS.pine"
OUT="$HOME/Downloads/FnO_RS.pine"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

if ! curl -fsSL --max-time 60 "$URL" -o "$TMP"; then
  echo "Could not download the script. Check your internet connection and try again."; exit 1
fi
if ! head -1 "$TMP" | grep -q '^//@version=6' || ! grep -q 'string RS_ASOF' "$TMP"; then
  echo "The downloaded file does not look like the FnO RS script. Nothing copied."; exit 1
fi

ASOF=$(sed -n 's/^string RS_ASOF = "\(.*\)"/\1/p' "$TMP")
PREV=$(sed -n 's/^string RS_PREV = "\(.*\)"/\1/p' "$TMP")
SIZE=$(wc -c < "$TMP" | tr -d ' ')

# Age of the data in days (macOS date syntax first, GNU date as a fallback); skipped if the date cannot be read
EPOCH=$(date -j -f "%Y-%m-%d" "$ASOF" +%s 2>/dev/null || date -d "$ASOF" +%s 2>/dev/null || echo "")
AGE=""
[ -n "$EPOCH" ] && AGE=$(( ( $(date +%s) - EPOCH ) / 86400 ))

cp "$TMP" "$OUT"
if command -v pbcopy >/dev/null 2>&1; then
  pbcopy < "$TMP"
  echo "Copied to clipboard."
else
  echo "pbcopy not found (this is not a Mac?). Script saved to the file only."
fi
echo "Data as of $ASOF (previous week $PREV), $SIZE characters."
echo "Saved copy: $OUT"
if [ -n "$AGE" ] && [ "$AGE" -gt 8 ]; then
  echo "WARNING: this data is $AGE days old. The Friday job may not have run yet or may have failed."
fi
echo
echo "Next: TradingView > Pine Editor > select all > paste > Save, then add the new copy to your chart and remove the old one."
