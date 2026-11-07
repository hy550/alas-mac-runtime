#!/bin/zsh
# One-off, 2026-11-07: Rust supervisor trial. Builds and installs .local/bin/alas-supervisor,
# then stops ALAS and starts it again under the Rust watchdog (schedulers that were
# running are resumed). Log: .local/profile/out/supervisor-trial.log
cd -- "${0:A:h:h}" || exit 1
export PATH="$HOME/.cargo/bin:$PATH"
mkdir -p .local/profile/out .local/bin
LOG=.local/profile/out/supervisor-trial.log
{
  print "== $(date '+%Y-%m-%d %H:%M:%S') switch to Rust watchdog"
  (cd .local/supervisor && cargo build --release -q) || { print "build failed"; exit 1; }
  install -m 755 .local/supervisor/target/release/alas-supervisor .local/bin/alas-supervisor.new &&
    mv -f .local/bin/alas-supervisor.new .local/bin/alas-supervisor || exit 1
  print "== installed $(stat -f %z .local/bin/alas-supervisor) bytes"
  print "== before"; .local/bin/alas-supervisor status
  running=$(cat config/runningalas 2>/dev/null)
  print "== running schedulers: ${running//$'\n'/ }"
  if ! .local/bin/alas-supervisor stop; then
    [[ -n $running ]] && print -r -- "$running" >> config/reloadalas
    print "stop failed; ALAS may be partly stopped:"; .local/bin/alas-supervisor status; exit 1
  fi
  [[ -n $running ]] && print -r -- "$running" >> config/reloadalas
  if ! .local/bin/alas-supervisor start --supervised --no-browser; then
    print "supervised start failed"; sleep 5
    if ! .local/bin/alas-supervisor status >/dev/null 2>&1; then
      print "nothing running; falling back to the Python launcher"
      ./"Start ALAS.command" --no-browser; print "python start exit=$?"
    fi
  fi
  sleep 3
  print "== after"; .local/bin/alas-supervisor status
  print "== watchdog log"; tail -5 .local/alas-supervisor.log
  print "== done"
} 2>&1 | tee -a "$LOG"
