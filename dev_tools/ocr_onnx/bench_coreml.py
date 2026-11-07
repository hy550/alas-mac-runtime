"""
Compare ONNX Runtime CPU with the Core ML execution provider (Neural Engine /
GPU) for ALAS OCR on this Mac.

    .local/alas_env.py --exec --set ALAS_OCR_CAPTURE=0 -- dev_tools/ocr_onnx/bench_coreml.py [capture folder]

Each setting runs in a fresh process over every captured batch (default
log/ocr_capture), checks the text against what MXNet gave, and reports load +
first-call time, ms per batch (median, p95), CPU time used by the process per
batch, peak memory, and how many graph nodes Core ML actually took. Read-only:
it does not touch ALAS or its settings.
"""
import glob
import json
import os
import resource
import statistics
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
EPOCH = dict(azur_lane=15, azur_lane_jp=20, cnocr=39, jp=125, tw=63)

# Flag values from onnxruntime coreml_provider_factory.h (1.19).
NONE, CPU_ONLY, SUBGRAPH, ANE_ONLY, STATIC, MLPROGRAM, CPU_GPU = 0, 1, 2, 4, 8, 16, 32
SETTINGS = [
    ('cpu (current)', None),
    ('coreml all units', {'coreml_flags': NONE}),
    ('coreml neural engine only', {'coreml_flags': ANE_ONLY}),
    ('coreml cpu+gpu', {'coreml_flags': CPU_GPU}),
    ('coreml mlprogram all', {'coreml_flags': MLPROGRAM}),
    ('coreml mlprogram neural engine', {'coreml_flags': MLPROGRAM | ANE_ONLY}),
    # Option names used by newer onnxruntime; tried in case 1.19 understands them.
    ('coreml new-style ALL', {'MLComputeUnits': 'ALL', 'ModelFormat': 'MLProgram'}),
    ('coreml new-style CPUAndNeuralEngine', {'MLComputeUnits': 'CPUAndNeuralEngine', 'ModelFormat': 'MLProgram'}),
]


def cpu_seconds():
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_utime + r.ru_stime


def child(folder, index):
    sys.path.insert(0, ROOT)
    import onnxruntime as ort
    name, options = SETTINGS[index]
    real_session = ort.InferenceSession
    sessions = []

    def make_session(path, sess_options=None, providers=None, **kw):
        if options is not None:
            sess_options = sess_options or ort.SessionOptions()
            sess_options.log_severity_level = 0  # print Core ML partition info to stderr
            providers = [('CoreMLExecutionProvider', options), 'CPUExecutionProvider']
        s = real_session(path, sess_options=sess_options, providers=providers, **kw)
        sessions.append(s)
        return s

    ort.InferenceSession = make_session
    from module.ocr.ocr_backend import load_capture
    from module.ocr.onnx_ocr import OnnxOcr
    engines, wrong, times, cpus, load = {}, [], [], [], {}
    for path in sorted(glob.glob(os.path.join(folder, '*', '*.npz'))):
        model, images, alphabet, expected = load_capture(path)
        if not images:
            continue
        if model not in engines:
            start = time.perf_counter()
            engines[model] = OnnxOcr(model_epoch=EPOCH[model], root=f'./bin/cnocr_models/{model}', name=model)
            engines[model].atomic_ocr_for_single_lines(images, alphabet)
            load[model] = round((time.perf_counter() - start) * 1000)
        c0, t0 = cpu_seconds(), time.perf_counter()
        got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
        times.append((time.perf_counter() - t0) * 1000)
        cpus.append((cpu_seconds() - c0) * 1000)
        if got != expected:
            wrong.append([os.path.relpath(path, folder), expected, got])
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    times.sort()
    print(json.dumps(dict(
        providers=sorted({p for s in sessions for p in s.get_providers()}),
        batches=len(times), wrong=wrong, load_ms=load,
        median=statistics.median(times), p95=times[int(len(times) * 0.95)], worst=times[-1],
        mean=statistics.mean(times), cpu=statistics.mean(cpus),
        rss_mb=rss / 2 ** 20 if sys.platform == 'darwin' else rss / 2 ** 10)))


def partitions(stderr):
    lines = [line.strip() for line in stderr.splitlines()
             if 'number of partitions supported by CoreML' in line or 'number of nodes supported by CoreML' in line]
    return sorted(set(line[line.find('number'):] for line in lines))


def main():
    folder = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'log', 'ocr_capture'))
    print(f'Captures: {folder}')
    print(f'{"setting":38} {"differ":>6} {"median":>7} {"p95":>7} {"worst":>7} {"cpu/batch":>9} {"peak MB":>7}  load ms')
    for index, (name, _) in enumerate(SETTINGS):
        out = subprocess.run([sys.executable, __file__, '--child', folder, str(index)], cwd=ROOT,
                             capture_output=True, text=True, timeout=1800)
        try:
            r = json.loads(out.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            error = [l for l in out.stderr.strip().splitlines() if l.strip()][-1:] or ['no output']
            print(f'{name:38} FAILED: {error[0][:200]}')
            continue
        if index and 'CoreMLExecutionProvider' not in r['providers']:
            print(f'{name:38} Core ML not used (providers {r["providers"]})')
            continue
        print(f'{name:38} {len(r["wrong"]):>6} {r["median"]:>6.2f}  {r["p95"]:>6.2f}  {r["worst"]:>6.1f}  '
              f'{r["cpu"]:>8.2f}  {r["rss_mb"]:>7.0f}  {r["load_ms"]}')
        for line in partitions(out.stderr):
            print(f'{"":40}{line}')
        for item in r['wrong'][:5]:
            print(f'{"":40}differs: {item}')
    print('Times are ms per OCR batch; cpu/batch is CPU ms the process used (Neural Engine/GPU work is not counted).')


if __name__ == '__main__':
    if len(sys.argv) > 3 and sys.argv[1] == '--child':
        child(sys.argv[2], int(sys.argv[3]))
    else:
        main()
