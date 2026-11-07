OCR batches captured from real ALAS runs on this Mac (CN server) on 2026-11-06,
with ALAS_OCR_CAPTURE=1, each holding the input images, the candidate alphabet
and the answer cnocr 1.2.3 / MXNet 1.5.1 gave. 197 of the 865 non-empty
captures: every distinct answer for cnocr, every multi-image batch, and an even
spread of the rest for azur_lane.

Left out: cnocr/20261106-163826_47711_000212.npz. Its first character is a near
tie (top probability 0.52) that MXNet 1.5.1 read as "′" and both MXNet 1.9.1 and
ONNX Runtime read as "，"; it is float noise between MXNet versions, not an
ONNX conversion error.

Read one with module.ocr.ocr_backend.load_capture(path).
