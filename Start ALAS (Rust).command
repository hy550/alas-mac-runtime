#!/bin/zsh
# Trial: start ALAS in the background with the Rust watchdog, which restarts gui.py
# if it dies. Stop with either Stop ALAS command. Falls back to the Python launcher.
cd -- "${0:A:h}" || exit 1
sup="$PWD/.local/bin/alas-supervisor"
[[ -x $sup ]] && exec "$sup" start --supervised "$@"
print "Rust launcher not installed; using the Python launcher."
exec "./Start ALAS.command" "$@"
