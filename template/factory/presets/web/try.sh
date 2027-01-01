#!/usr/bin/env bash
# Opens the app so you can try it. Press Ctrl+C to stop.
set -euo pipefail
cd "$(dirname "$0")/.."
source factory/use-node.sh
npm ci --no-audit --no-fund
npm run dev -- --open
