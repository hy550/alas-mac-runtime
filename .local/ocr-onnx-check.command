#!/bin/bash
# ONNX OCR Phase 2 on this Mac: install onnxruntime into .local/env, then test and time it.
# Safe to run while ALAS is running; ALAS keeps using MXNet until ALAS_OCR_BACKEND is changed.
# Output is also saved to .local/profile/out/ocr-onnx-check.log.
cd "$(dirname "$0")/.." || exit 1
mkdir -p .local/profile/out
LOG=.local/profile/out/ocr-onnx-check.log
{
  echo "== $(date '+%Y-%m-%d %H:%M:%S') ocr-onnx-check"
  PY=.local/env/bin/python
  if ! "$PY" -c 'import onnxruntime' 2>/dev/null; then
    echo "== installing onnxruntime 1.19.2"
    PYTHONNOUSERSITE=1 "$PY" -m pip install --only-binary=:all: 'onnxruntime==1.19.2' || { echo "INSTALL FAILED"; exit 1; }
  fi
  "$PY" -c 'import onnxruntime as o; print("onnxruntime", o.__version__, o.get_available_providers())'
  echo "== pip check"
  PYTHONNOUSERSITE=1 "$PY" -m pip check
  echo "== OCR tests"
  .local/run-tests.sh tests/ocr -q -W ignore
  echo "== bench on the test set"
  "$PY" .local/alas_env.py --exec --set ALAS_OCR_CAPTURE=0 -- dev_tools/ocr_onnx/bench.py
  echo "== bench on all captures"
  "$PY" .local/alas_env.py --exec --set ALAS_OCR_CAPTURE=0 -- dev_tools/ocr_onnx/bench.py log/ocr_capture
  echo "== done"
} 2>&1 | tee -a "$LOG"
echo
echo "Saved to $LOG. You can close this window."
