#!/bin/zsh
# Start the 24 h CPU/memory baseline recorder in the background.
# It only reads process stats and ALAS logs; ALAS itself is not touched.
# Results: .local/profile/out/. Stop early with: pkill -f task-cpu-sidecar.py
cd -- "${0:A:h}/../.." || exit 1
mkdir -p .local/profile/out
nohup "$PWD/.local/env/bin/python" -u "$PWD/.local/profile/task-cpu-sidecar.py" --hours "${1:-24}" \
  >> .local/profile/out/sidecar.log 2>&1 &
disown
echo "Baseline recorder started (PID $!). You can close this window."
