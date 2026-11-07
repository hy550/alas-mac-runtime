"""
Check and time the ONNX OCR engine on this Mac (ONNX plan Phase 2/3).

    .local/alas_env.py --exec --set ALAS_OCR_CAPTURE=0 -- dev_tools/ocr_onnx/bench.py [capture folder]

For each thread/arena setting it runs every captured batch (default
tests/ocr/corpus, or e.g. log/ocr_capture) in a fresh process, checks the
answer against what cnocr/MXNet gave when it was captured, and prints time per
batch and peak memory. No MXNet is loaded.
"""
import glob
import json
import os
import resource
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SETTINGS = [('1', '1'), ('2', '1'), ('1', '0'), ('2', '0')]  # (threads, arena)
EPOCH = dict(azur_lane=15, azur_lane_jp=20, cnocr=39, jp=125, tw=63)


def child(folder):
    sys.path.insert(0, ROOT)
    from module.ocr.ocr_backend import load_capture
    from module.ocr.onnx_ocr import OnnxOcr
    engines, n, wrong, spent = {}, 0, [], 0.0
    for path in sorted(glob.glob(os.path.join(folder, '*', '*.npz'))):
        model, images, alphabet, expected = load_capture(path)
        if not images:
            continue
        if model not in engines:
            engines[model] = OnnxOcr(model_epoch=EPOCH[model], root=f'./bin/cnocr_models/{model}', name=model)
            engines[model].atomic_ocr_for_single_lines(images, alphabet)  # load + warm up
        start = time.perf_counter()
        got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
        spent += time.perf_counter() - start
        n += 1
        if got != expected:
            wrong.append([os.path.relpath(path, folder), expected, got])
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mb = rss / 2 ** 20 if sys.platform == 'darwin' else rss / 2 ** 10
    print(json.dumps(dict(batches=n, wrong=wrong, ms=spent / max(n, 1) * 1000, rss_mb=rss_mb)))


def main():
    folder = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'tests', 'ocr', 'corpus'))
    print(f'Captures: {folder}')
    for threads, arena in SETTINGS:
        env = dict(os.environ, ALAS_OCR_ORT_THREADS=threads, ALAS_OCR_ORT_ARENA=arena)
        out = subprocess.run([sys.executable, __file__, '--child', folder], cwd=ROOT, env=env,
                             capture_output=True, text=True)
        if out.returncode != 0:
            print(out.stderr[-2000:])
            sys.exit(1)
        r = json.loads(out.stdout.strip().splitlines()[-1])
        print(f'threads={threads} arena={arena}: {r["batches"]} batches, {len(r["wrong"])} differ, '
              f'{r["ms"]:.2f} ms/batch, peak memory {r["rss_mb"]:.0f} MB')
        for item in r['wrong'][:10]:
            print('   differs:', item)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--child':
        child(sys.argv[2])
    else:
        main()
