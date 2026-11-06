#!/bin/zsh
# Run the test suite with the same environment ALAS runs with.
# pytest lives in .local/test-deps so the runtime env stays untouched.
# Usage: .local/run-tests.sh [pytest args]   (default: tests -q)
# Baseline on 2026-11-03: 1833 passed, 99 ScreenshotNotFound-only failures
# (upstream keeps collection/ out of git).
cd -- "${0:A:h}/.." || exit 1
py="$PWD/.local/env/bin/python"
deps="$PWD/.local/test-deps"
if [[ ! -d $deps/pytest ]]; then
  "$py" -m pip install --quiet --disable-pip-version-check --target "$deps" "pytest==8.3.5" || exit 1
fi
(( $# )) || set -- tests -q
export PYTHONPATH="$deps${PYTHONPATH:+:$PYTHONPATH}"
# OCR capture stays off in tests so they never write to log/ocr_capture.
exec "$py" "$PWD/.local/alas_env.py" --exec --set ALAS_OCR_CAPTURE=0 -- -m pytest -p no:cacheprovider "$@"
