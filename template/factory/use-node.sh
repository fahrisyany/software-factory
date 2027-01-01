# Source this from the project folder. It picks the newest installed Node of the version in
# .nvmrc, so workers, checks and you all use the same one.
want="$(sed 's/^v//; s/\..*//' .nvmrc 2>/dev/null | tr -cd '0-9')"
have="$(node -v 2>/dev/null | sed 's/^v//; s/\..*//')"
if [ -n "$want" ] && [ "$have" != "$want" ]; then
  found="$(ls "$HOME/.nvm/versions/node" 2>/dev/null | grep "^v$want\." | sort -V | tail -1)"
  if [ -z "$found" ]; then
    echo "This project needs Node $want. Install it, for example with: nvm install $want" >&2
    return 1
  fi
  export PATH="$HOME/.nvm/versions/node/$found/bin:$PATH"
fi
