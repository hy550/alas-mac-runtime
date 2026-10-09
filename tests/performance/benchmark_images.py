"""Offline image benchmark: run from the project root with its Python runtime.

Compares the original implementations to the optimized helpers on synthetic
screenshots. No device connection or OCR model inference is performed.
"""
import gc
import json
from pathlib import Path
import statistics
import sys
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cv2
import numpy as np

from module.base.utils import rgb2luma
from module.ocr.ocr import OcrYuv


def original_luma(image):
    return cv2.split(cv2.cvtColor(image, cv2.COLOR_RGB2YUV))[0]


def original_ocr(image, ocr):
    y = original_luma(image)
    letter_y = (np.ones(y.shape) * ocr.letter_y).astype(np.uint8)
    return cv2.multiply(cv2.absdiff(y, letter_y), 255.0 / ocr.threshold)


def measure(before, after, loops):
    np.testing.assert_array_equal(before(), after())
    functions = (before, after)
    samples = [[], []]
    for function in functions:
        for _ in range(20):
            function()
    for batch in range(7):
        for index in (range(2) if batch % 2 else reversed(range(2))):
            function = functions[index]
            wall_start, cpu_start = time.perf_counter(), time.process_time()
            for _ in range(loops):
                function()
            samples[index].append(((time.perf_counter() - wall_start) / loops * 1e6,
                                   (time.process_time() - cpu_start) / loops * 1e6))
    results = []
    for function, timings in zip(functions, samples):
        gc.collect()
        tracemalloc.start()
        result = function()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        results.append(dict(wall_us=statistics.median(t[0] for t in timings),
                            cpu_us=statistics.median(t[1] for t in timings),
                            traced_peak_bytes=peak))
    return dict(before=results[0], after=results[1], loops_per_batch=loops)


def main():
    rng = np.random.RandomState(10602)
    report = dict(python=sys.version, numpy=np.__version__, opencv=cv2.__version__,
                  opencv_threads=cv2.getNumThreads(),
                  method='Synthetic RGB uint8; seven alternating batches; 20 warmups; median per call; '
                         'tracemalloc measured separately, excluding input; function-level results only.',
                  results=[])
    for height, width in ((20, 80), (40, 240), (720, 1280)):
        image = rng.randint(0, 256, (height, width, 3), dtype=np.uint8)
        loops = 3000 if height < 720 else 300
        luma = measure(lambda: original_luma(image), lambda: rgb2luma(image), loops)
        ocr = OcrYuv((0, 0, width, height), letter=(50, 100, 200), threshold=128)
        ocr.letter_y
        preprocess = measure(lambda: original_ocr(image, ocr), lambda: ocr.pre_process(image), loops)
        report['results'].append(dict(width=width, height=height, luma=luma, ocr_yuv=preprocess))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
