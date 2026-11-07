#!/bin/bash
# Try ONNX OCR on Core ML (Neural Engine / GPU) vs CPU, on the captured OCR batches.
# Read-only and safe while ALAS runs in shadow mode. Takes a few minutes.
# Output is also saved to .local/profile/out/ocr-coreml-bench.log.
cd "$(dirname "$0")/.." || exit 1
mkdir -p .local/profile/out
LOG=.local/profile/out/ocr-coreml-bench.log
{
  echo "== $(date '+%Y-%m-%d %H:%M:%S') ocr-coreml-bench on $(sysctl -n machdep.cpu.brand_string)"
  .local/env/bin/python .local/alas_env.py --exec --set ALAS_OCR_CAPTURE=0 -- dev_tools/ocr_onnx/bench_coreml.py
  echo "== done"
} 2>&1 | tee -a "$LOG"
echo
echo "Saved to $LOG. You can close this window."
