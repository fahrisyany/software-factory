#!/usr/bin/env bash
# The factory runs this after every task, inside the worker's copy of the project.
# The copy is clean: install what you need here. Files that git ignores are missing.
# Exit 0 means the task passes. Keep it fast.
set -euo pipefail

# Delete these two lines once the real checks below are right for your project.
echo "No checks are set up yet: edit factory/check.sh" >&2
exit 1

# Example for a Node project. Use `npm install` until there is a package-lock.json.
# export PATH="$HOME/.nvm/versions/node/v22.14.0/bin:$PATH"
# npm ci
# npm run typecheck
# npm run lint
# npm test
# npm run build
# npm audit --omit=dev --audit-level=high   # known security problems in what you ship
#
# For a web app, one short test in a real browser. It needs @playwright/test.
# npx playwright install chromium           # does nothing if it's already there
# npm run test:e2e
