"""Offline teardown benchmark; never constructs a device connection.

Run from the repository with its Python runtime. The baseline is the original
Connection.release_resource implementation. Cyclic GC is disabled only during
each batch to measure memory left waiting for collection separately from CPU
cost. This measures retained Python/NumPy allocations, not live process RSS.
"""
import gc
import json
from pathlib import Path
import statistics
import sys
import time
import tracemalloc
import weakref

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np

from module.base.decorator import del_cached_property
from module.device.device import Device


def original_release(device):
    del_cached_property(device, 'hermit_session')
    del_cached_property(device, 'droidcast_session')
    del_cached_property(device, '_minitouch_builder')
    del_cached_property(device, '_maatouch_builder')
    del_cached_property(device, 'reverse_server')


def make_device():
    device = object.__new__(Device)
    device.image = np.ones((720, 1280, 3), dtype=np.uint8)
    device.screenshot_methods
    device.click_methods
    return device


def measure(release, count=24, trace=False):
    gc.collect()
    gc_enabled = gc.isenabled()
    gc.disable()
    if trace:
        tracemalloc.start()
    try:
        devices = [make_device() for _ in range(count)]
        refs = [weakref.ref(device) for device in devices]
        wall_start, cpu_start = time.perf_counter(), time.process_time()
        while devices:
            device = devices.pop()
            release(device)
            del device
        cpu_us = (time.process_time() - cpu_start) / count * 1e6
        wall_us = (time.perf_counter() - wall_start) / count * 1e6
        alive = sum(ref() is not None for ref in refs)
        result = dict(devices_awaiting_gc=alive,
                      retained_image_bytes=alive * 720 * 1280 * 3)
        if trace:
            retained, peak = tracemalloc.get_traced_memory()
            result.update(retained_bytes=retained, peak_bytes=peak)
        else:
            result.update(cpu_us_per_disposal=cpu_us, wall_us_per_disposal=wall_us)
        return result
    finally:
        if trace:
            tracemalloc.stop()
        gc.collect()
        if gc_enabled:
            gc.enable()


def main():
    samples = [[], []]
    methods = (original_release, Device.release_resource)
    for batch in range(7):
        for index in (range(2) if batch % 2 else reversed(range(2))):
            samples[index].append(measure(methods[index]))
    results = []
    for method, method_samples in zip(methods, samples):
        result = {key: statistics.median(sample[key] for sample in method_samples)
                  for key in method_samples[0]}
        result.update(measure(method, trace=True))
        results.append(result)
    print(json.dumps(dict(
        python=sys.version, numpy=np.__version__,
        method='24 disconnected Device shells per batch, one RGB 1280x720 frame each; '
               'seven alternating batches; medians; no cyclic GC during measurement; '
               'allocation precedes CPU timing; cleanup and reference disposal are timed; '
               'tracemalloc measured separately from CPU samples; baseline defers '
               'image deallocation until the later unmeasured GC.',
        before=results[0], after=results[1]), indent=2))


if __name__ == '__main__':
    main()
