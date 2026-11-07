#!/bin/bash
# Rust supervisor plan, Phase 0: back up the launcher files, install Rust (rustup,
# into ~/.cargo and ~/.rustup only), build the small spike in .local/supervisor-spike
# and run it. Read-only for ALAS: it does not stop, start or change ALAS.
# Output is also saved to .local/profile/out/supervisor-phase0.log.
cd "$(dirname "$0")/.." || exit 1
ROOT="$PWD"
mkdir -p .local/profile/out
LOG=.local/profile/out/supervisor-phase0.log
{
  echo "== $(date '+%Y-%m-%d %H:%M:%S') supervisor phase 0 on $(sw_vers -productVersion) $(uname -m)"
  BK=.local/update-backups/2026-11-07-supervisor
  if [ ! -d "$BK" ]; then
    mkdir -p "$BK"
    cp -p "Start ALAS.command" "Stop ALAS.command" "Recover ALAS.command" gui.py .local/alas-background.py .local/alas_env.py .local/alas-env.json "$BK"/
    cp -p .local/alas-background.json "$BK"/ 2>/dev/null
    echo "== backup in $BK:"; ls "$BK"
  fi
  if [ ! -x "$HOME/.cargo/bin/cargo" ]; then
    echo "== installing Rust (rustup, minimal profile)"
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --no-modify-path || { echo "RUSTUP FAILED"; exit 1; }
  fi
  export PATH="$HOME/.cargo/bin:$PATH"
  rustc --version; cargo --version
  echo "== building spike"
  (cd .local/supervisor-spike && cargo build --release -q) || { echo "BUILD FAILED"; exit 1; }
  echo "== running spike (if macOS asks for permission, note the exact wording)"
  .local/supervisor-spike/target/release/alas-supervisor-spike "$ROOT"
  echo "== same Accessibility query straight from this Terminal, for comparison"
  /usr/bin/osascript -e 'tell application "System Events" to get count of windows of application process "Finder"'; echo "exit=$?"
  echo "== done"
} 2>&1 | tee -a "$LOG"
echo
echo "Saved to $LOG. You can close this window."
