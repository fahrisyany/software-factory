#!/usr/bin/env bash
# Usage: ./new-project.sh ~/my-app
set -euo pipefail
[ $# -eq 1 ] || { echo "Usage: $0 <new folder>" >&2; exit 2; }
[ ! -e "$1" ] || { echo "$1 already exists. Choose a new folder." >&2; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$1"
cp -R "$here/template/." "$1/"
cd "$1"
git init -q -b main
git add -A
git commit -q -m "Start from the software-factory template"
echo "Created $PWD. Next: fill in AGENTS.md, factory/check.sh and tasks/001-*.md"
