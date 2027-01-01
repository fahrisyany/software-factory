#!/usr/bin/env bash
# Starts a new app.
#   ./new-project.sh ~/my-app            guided: describe your idea and approve the plan
#   ./new-project.sh --manual ~/my-app   only copies the template, and you fill it in
set -euo pipefail

manual=""
if [ "${1:-}" = "--manual" ]; then manual=yes; shift; fi
folder="${1:-}"
if [ -z "$folder" ] && [ -z "$manual" ]; then
  read -r -p "Folder for the new app, such as ~/my-app: " folder
  folder="${folder/#\~/$HOME}"
fi
if [ -z "$folder" ] || [ $# -gt 1 ]; then
  echo "Usage: $0 [--manual] <new folder>" >&2
  exit 2
fi
[ ! -e "$folder" ] || { echo "$folder already exists. Choose a new folder." >&2; exit 1; }

missing=""
need() { missing="$missing"$'\n'"- $1"; }
command -v git > /dev/null || need "git: https://git-scm.com/downloads"
if command -v git > /dev/null && ! git var GIT_AUTHOR_IDENT > /dev/null 2>&1; then
  need "your name in git: git config --global user.name \"Your Name\" && git config --global user.email you@example.com"
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2> /dev/null || need "Python 3.9 or newer: https://www.python.org/downloads/"
if [ -z "$manual" ]; then
  if ! command -v claude > /dev/null; then
    need "Claude Code: https://code.claude.com/docs"
  elif claude auth status 2> /dev/null | grep -q '"loggedIn": *false'; then
    need "a Claude sign-in: run claude auth login"
  fi
fi
if [ -n "$missing" ]; then
  echo "Before you start, set up:$missing" >&2
  exit 1
fi

here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$folder"
cp -R "$here/template/." "$folder/"
cd "$folder"
git init -q -b main
git add -A
git commit -q -m "Start from the software-factory template"
if [ -n "$manual" ]; then
  echo "Created $PWD. Next: fill in AGENTS.md, factory/check.sh and tasks/001-*.md"
else
  echo "Created $PWD"
  exec python3 factory/factory.py plan
fi
