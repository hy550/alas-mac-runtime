#!/bin/zsh
# Trial: stop ALAS and its Rust watchdog. Falls back to the Python launcher.
cd -- "${0:A:h}" || exit 1
sup="$PWD/.local/bin/alas-supervisor"
port=$(awk '/^[[:space:]]*WebuiPort:/{print $2; exit}' "$PWD/config/deploy.yaml" 2>/dev/null)
port=${port:-22267}
[[ -x $sup ]] && exec "$sup" --port "$port" stop "$@"
exec "./Stop ALAS.command" "$@"
