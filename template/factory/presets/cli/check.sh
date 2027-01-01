#!/usr/bin/env bash
# The factory runs this after every task, inside a clean copy of the worker's project.
# Exit 0 means the task passes.
set -euo pipefail
source factory/use-node.sh

npm ci --no-fund
npm run typecheck
npm run lint
npm test
npm run build
npm start --silent -- --help > /dev/null            # the built command really starts
npm audit --omit=dev --audit-level=high             # known security problems in what you ship
