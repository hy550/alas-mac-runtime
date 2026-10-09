#!/bin/zsh
cd -- "${0:A:h}" || exit 1
export PYTHONNOUSERSITE=1
exec "$PWD/.local/env/bin/python" "$PWD/.local/alas-background.py" start "$@"
