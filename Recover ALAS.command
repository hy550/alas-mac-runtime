#!/bin/zsh
# Opened by ALAS (mac_awake.recover_if_session_ended) after a WindowServer crash:
# ALAS survives in the ended login session and cannot see the display, so Stop and
# Start it here, from Terminal in the live session.
cd -- "${0:A:h}" || exit 1
export PYTHONNOUSERSITE=1
sup="$PWD/.local/bin/alas-supervisor"
# Trial: under the Rust watchdog, recover with the Rust launcher so ALAS comes back
# watched. It checks, stops, resumes schedulers and starts under one lock.
watch=$([[ -x $sup ]] && "$sup" status 2>/dev/null)
if [[ $watch == *"Watchdog running ("* ]]; then
  exec "$sup" recover
fi
"$PWD/.local/env/bin/python" "$PWD/.local/alas-background.py" stale || exit 0
running=$(cat config/runningalas 2>/dev/null)
"./Stop ALAS.command" || exit 1
# Stop clears runningalas; reloadalas makes Start resume those schedulers.
[[ -n $running ]] && print -r -- "$running" >> config/reloadalas
exec "./Start ALAS.command" --no-browser
