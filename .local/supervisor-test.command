#!/bin/bash
# Rust supervisor: build and test .local/supervisor on this Mac, including checks
# against the live Python launcher. Read-only for ALAS (status only looks).
# Output is also saved to .local/profile/out/supervisor-test.log.
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.cargo/bin:$PATH"
mkdir -p .local/profile/out
LOG=.local/profile/out/supervisor-test.log
{
  echo "== $(date '+%Y-%m-%d %H:%M:%S') supervisor test, $(rustc --version)"
  cd .local/supervisor || exit 1
  ALAS_ROOT="$(cd ../.. && pwd)" cargo test --release 2>&1 | grep -v "^\s*Compiling\|^\s*Downloaded\|^\s*Downloading"
  cargo build --release -q && echo "== built $(ls -l target/release/alas-supervisor | awk '{print $5}') bytes"
  cd ../..
  echo "== alas-supervisor status"
  .local/supervisor/target/release/alas-supervisor status; echo "exit=$?"
  echo "== done"
} 2>&1 | tee -a "$LOG"
echo
echo "Saved to $LOG. You can close this window."
