#!/bin/zsh
# Opened at each login by a Login Item. After a WindowServer crash ALAS survives
# in the ended login session and cannot see the display, so Stop and Start it here.
cd -- "${0:A:h}" || exit 1
export PYTHONNOUSERSITE=1
"$PWD/.local/env/bin/python" "$PWD/.local/alas-background.py" stale || exit 0
running=$(cat config/runningalas 2>/dev/null)
"./Stop ALAS.command" || exit 1
# Stop clears runningalas; reloadalas makes Start resume those schedulers.
[[ -n $running ]] && print -r -- "$running" >> config/reloadalas
exec "./Start ALAS.command" --no-browser
