#!/usr/bin/env bash
# The factory runs this after every task, inside the worker's copy of the project.
# The copy is clean: install what you need here. Files that git ignores are missing.
# Exit 0 means the task passes. Keep it fast.
set -euo pipefail

# Replace these two lines with your real checks: types, lint, tests, build and known security
# problems in packages. Ready-made ones for Node are in factory/presets/; they need a .nvmrc file.
echo "No checks are set up yet: edit factory/check.sh" >&2
exit 1
