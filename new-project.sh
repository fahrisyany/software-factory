#!/usr/bin/env bash
# Starts a new app.
#   ./new-project.sh ~/my-app            guided: describe your idea and approve the plan
#   ./new-project.sh --manual ~/my-app   only copies the template, and you fill it in
#   ./new-project.sh --existing ~/repo   adds the factory to a repository you already have
# Add --copilot to run the workers with GitHub Copilot CLI instead of Claude Code.
set -euo pipefail

manual="" existing="" copilot=""
while [ $# -gt 0 ]; do
  case "$1" in
    --manual) manual=yes ;;
    --existing) existing=yes manual=yes ;;
    --copilot) copilot=yes ;;
    *) break ;;
  esac
  shift
done
folder="${1:-}"
if [ -z "$folder" ] && [ -z "$manual" ]; then
  read -r -p "Folder for the new app, such as ~/my-app: " folder
  folder="${folder/#\~/$HOME}"
fi
if [ -z "$folder" ] || [ $# -gt 1 ]; then
  echo "Usage: $0 [--copilot] [--manual | --existing] <folder>" >&2
  exit 2
fi
if [ -z "$existing" ]; then
  [ ! -e "$folder" ] || { echo "$folder already exists. Choose a new folder." >&2; exit 1; }
else
  git -C "$folder" rev-parse --git-dir > /dev/null 2>&1 || { echo "$folder is not a git repository." >&2; exit 1; }
  for name in factory tasks; do
    [ ! -e "$folder/$name" ] || { echo "$folder/$name already exists, so nothing was changed." >&2; exit 1; }
  done
fi

missing=""
need() { missing="$missing"$'\n'"- $1"; }
command -v git > /dev/null || need "git: https://git-scm.com/downloads"
if command -v git > /dev/null && ! git var GIT_AUTHOR_IDENT > /dev/null 2>&1; then
  need "your name in git: git config --global user.name \"Your Name\" && git config --global user.email you@example.com"
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2> /dev/null || need "Python 3.9 or newer: https://www.python.org/downloads/"
if [ -n "$copilot" ]; then
  command -v copilot > /dev/null || need "Copilot CLI: npm install -g @github/copilot, then: copilot login"
elif [ -z "$manual" ]; then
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
use_agent() {
  if [ -n "$copilot" ]; then mv factory/config.copilot.json factory/config.json
  else rm factory/config.copilot.json factory/copilot.py; fi
}
if [ -n "$existing" ]; then
  cd "$folder"
  cp -R "$here/template/factory" "$here/template/tasks" .
  rm -rf factory/__pycache__
  use_agent
  for name in AGENTS.md CLAUDE.md; do [ -e "$name" ] || cp "$here/template/$name" .; done
  [ ! -s .gitignore ] || [ -z "$(tail -c 1 .gitignore)" ] || echo >> .gitignore
  for line in .factory/ __pycache__/; do
    grep -qxF "$line" .gitignore 2> /dev/null || echo "$line" >> .gitignore
  done
  echo "Added the factory to $PWD. Next: check AGENTS.md, put your real checks in factory/check.sh, and commit."
  exit
fi
mkdir -p "$folder"
cp -R "$here/template/." "$folder/"
cd "$folder"
use_agent
git init -q -b main
git add -A
git commit -q -m "Start from the software-factory template"
if [ -n "$manual" ]; then
  echo "Created $PWD. Next: fill in AGENTS.md, factory/check.sh and tasks/001-*.md"
else
  echo "Created $PWD"
  exec python3 factory/factory.py plan
fi
