#!/bin/zsh
# Trial: stop ALAS and its Rust watchdog. Falls back to the Python launcher.
cd -- "${0:A:h}" || exit 1
sup="$PWD/.local/bin/alas-supervisor"
[[ -x $sup ]] && exec "$sup" stop "$@"
exec "./Stop ALAS.command" "$@"
