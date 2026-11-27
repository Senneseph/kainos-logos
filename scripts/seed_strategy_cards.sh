#!/bin/sh
# One-time seed: the owner's two argument strategies (declared verbatim
# 2026-11-26, in the estate session) become the first two live strategy
# cards (program/01 M3.6). Run through the strategy CLI (dogfood).
# Run once: re-adding a card is a named refusal (cards are versions).
set -e
D="data/strategy.sqlite"
K="python -m kainos.cli"

# ── card 1: correction, not attack ──
$K strategy add --db $D \
  --situation "opposing counsel states a fact incorrectly" \
  --move "correct the record by amendment, not attack (correction, not accusation)" \
  --tags '["duty-not-to-worsen"]' \
  --tribunal jury \
  --as-of 2026-11-26 > /dev/null

# ── card 2: the decent-person move ──
$K strategy add --db $D \
  --situation "dealing with a bad-faith counterparty" \
  --move "do the decent thing even when the law does not require it (the decent-person move)" \
  --tags '["decent-person-standard", "equity-over-the-letter"]' \
  --tribunal any \
  --as-of 2026-11-26 > /dev/null

echo "=== SEED DONE ==="
$K strategy list --db $D
