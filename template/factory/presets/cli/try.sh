#!/usr/bin/env bash
# Builds the command and runs it. Example: bash factory/try.sh --help
set -euo pipefail
cd "$(dirname "$0")/.."
source factory/use-node.sh
npm ci --no-audit --no-fund --silent
npm run build --silent
[ $# -gt 0 ] || set -- --help
npm start --silent -- "$@"
