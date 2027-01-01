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
npm audit --omit=dev --audit-level=high             # known security problems in what you ship
npx playwright install --only-shell chromium        # does nothing if it's already there
npm run test:e2e
