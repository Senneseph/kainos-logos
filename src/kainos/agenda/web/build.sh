#!/usr/bin/env bash
# Build the agenda PWA (TypeScript -> JS). Ledger 07: the human surface
# is TypeScript; bun is the build tool (present on the host), with a
# tsc fallback. Output: web/dist/ (what `agenda serve` ships).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dist
if command -v bun >/dev/null 2>&1; then
  bun build src/app.ts --target browser --outfile dist/app.js
  bun build src/sw.ts --target browser --outfile dist/sw.js
elif command -v tsc >/dev/null 2>&1; then
  tsc src/app.ts --outDir dist --module es2020 --target es2020 --lib es2020,dom --strict
  tsc src/sw.ts --outDir dist --module es2020 --target es2020 --lib es2020,webworker --strict
else
  echo "need bun or tsc on PATH" >&2
  exit 1
fi
cp index.html manifest.webmanifest icon.svg dist/
echo "built web/dist: $(ls dist | tr '\n' ' ')"
