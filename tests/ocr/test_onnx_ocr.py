"""ONNX OCR engine (module/ocr/onnx_ocr.py) and the onnx / shadow backends.

tests/ocr/corpus holds OCR batches captured from real ALAS runs on this Mac
(log/ocr_capture, see MAC-SETUP.md) with the answer cnocr/MXNet gave. The ONNX
engine has to give exactly the same answer.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / '.local' / 'ocr_hook'
CORPUS = Path(__file__).resolve().parent / 'corpus'
EPOCH = dict(azur_lane=15, azur_lane_jp=20, cnocr=39, jp=125, tw=63)

try:
    import onnxruntime  # noqa: F401
    HAS_ORT = True
except ImportError:
    HAS_ORT = False

try:
    import cnocr  # noqa: F401
    HAS_CNOCR = True
except ImportError:
    HAS_CNOCR = False


def model_args(name):
    return dict(model_name='densenet-lite-gru', model_epoch=EPOCH[name], root=f'./bin/cnocr_models/{name}', name=name)


class InCwd:
    def __enter__(self):
        self.old = os.getcwd()
        os.chdir(str(ROOT))

    def __exit__(self, *exc):
        os.chdir(self.old)


class DecodeTest(unittest.TestCase):
    def test_ctc_label(self):
        from module.ocr.onnx_ocr import ctc_label
        self.assertEqual(ctc_label([0, 3, 3, 0, 3, 5, 5, 0]), [3, 3, 5])
        self.assertEqual(ctc_label([]), [])
        self.assertEqual(ctc_label([7]), [7])

    @unittest.skipUnless(HAS_CNOCR, 'cnocr not installed')
    def test_ctc_label_same_as_cnocr(self):
        import numpy as np
        from cnocr.fit.ctc_metrics import CtcMetrics
        from module.ocr.onnx_ocr import ctc_label
        rng = np.random.RandomState(0)
        for _ in range(200):
            seq = rng.randint(0, 4, size=rng.randint(0, 30)).tolist()
            self.assertEqual(ctc_label(seq), CtcMetrics.ctc_label(seq)[0])

    def test_read_charset(self):
        from module.ocr.onnx_ocr import read_charset
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'label_cn.txt')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('a\n<space>\n中\n')
            alphabet, inv = read_charset(path)
        self.assertEqual(alphabet, [None, 'a', ' ', '中'])
        self.assertEqual(inv[' '], 2)


@unittest.skipUnless(HAS_ORT, 'onnxruntime not installed')
class OnnxCorpusTest(unittest.TestCase):
    def test_corpus_matches_mxnet_answers(self):
        from module.ocr.ocr_backend import load_capture
        from module.ocr.onnx_ocr import OnnxOcr
        files = sorted(CORPUS.glob('*/*.npz'))
        self.assertGreater(len(files), 100)
        engines, wrong = {}, []
        with InCwd():
            for path in files:
                model, images, alphabet, expected = load_capture(path)
                if model not in engines:
                    engines[model] = OnnxOcr(**model_args(model))
                got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
                if got != expected:
                    wrong.append((path.name, expected, got))
        self.assertEqual(wrong, [])

    def test_api_shapes(self):
        import numpy as np
        from module.ocr.onnx_ocr import OnnxOcr
        image = np.full((26, 90), 255, np.uint8)
        image[5:21, 10:14] = 0
        with InCwd():
            ocr = OnnxOcr(**model_args('azur_lane'))
            self.assertEqual(ocr.atomic_ocr_for_single_lines([], '0123456789'), [])
            lines = ocr.atomic_ocr_for_single_lines([image, image[:, :40]], '0123456789')
            self.assertEqual(ocr.atomic_ocr_for_single_line(image, '0123456789'), lines[0])
            ocr.set_cand_alphabet(None)
            self.assertEqual(ocr.ocr_for_single_line(image), ocr.ocr_for_single_lines([image])[0])

    def test_wrong_weights_are_refused(self):
        from module.ocr.onnx_ocr import OnnxModelMismatch, OnnxOcr
        with InCwd():
            args = model_args('azur_lane')
            args['model_epoch'] = 14
            with self.assertRaises(OnnxModelMismatch):
                OnnxOcr(**args).ocr_for_single_lines([])


_CHILD = r'''
import json, sys
import numpy as np
from module.ocr.al_ocr import AlOcr
from module.ocr.ocr_backend import load_capture
files, mode = sys.argv[1:-1], sys.argv[-1]
out, engines = [], {}
for f in files:
    model, images, alphabet, expected = load_capture(f)
    if model not in engines:
        engines[model] = AlOcr(model_name='densenet-lite-gru', model_epoch=dict(azur_lane=15, cnocr=39)[model],
                               root='./bin/cnocr_models/' + model, name=model)
        if mode == 'shadow-break':  # make ONNX disagree, to see the difference recorded
            shadow = engines[model]._shadow_engine()
            shadow.atomic_ocr_for_single_lines = lambda imgs, cand=None: [['X'] for _ in imgs]
    got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
    out.append(got == expected)
info = {m: getattr(e, 'engine_name', type(e).__mro__[1].__module__) for m, e in engines.items()}
print(json.dumps(dict(ok=out, engines=info, mxnet_loaded='mxnet' in sys.modules)))
'''


def run_child(env_extra, files, mode=''):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(HOOK), str(ROOT), os.environ.get('PYTHONPATH', '')]),
               ALAS_OCR_CAPTURE='0', **env_extra)
    out = subprocess.run([sys.executable, '-c', _CHILD] + [str(f) for f in files] + [mode or 'plain'],
                         cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        raise AssertionError(out.stderr[-3000:])
    # ALAS's logger writes to stdout; the child's last stdout line is its JSON result.
    return json.loads(out.stdout.strip().splitlines()[-1]), out.stdout + out.stderr


def sample_files():
    files = sorted(CORPUS.glob('azur_lane/*.npz'))[:10] + sorted(CORPUS.glob('cnocr/*.npz'))[:5]
    assert files, 'corpus missing'
    return files


@unittest.skipUnless(HAS_ORT, 'onnxruntime not installed')
class BackendModeTest(unittest.TestCase):
    def test_onnx_mode_does_not_load_mxnet(self):
        result, log = run_child(dict(ALAS_OCR_BACKEND='onnx'), sample_files())
        self.assertTrue(all(result['ok']), log)
        self.assertEqual(set(result['engines'].values()), {'onnx'})
        self.assertFalse(result['mxnet_loaded'])
        self.assertIn('OCR backend: onnx', log)

    @unittest.skipUnless(HAS_CNOCR, 'cnocr not installed')
    def test_onnx_mode_falls_back_to_mxnet(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(str(ROOT / 'bin' / 'onnx_models' / 'manifest.json'), tmp)  # no .onnx files
            result, log = run_child(dict(ALAS_OCR_BACKEND='onnx', ALAS_ONNX_MODEL_DIR=tmp), sample_files())
        self.assertTrue(all(result['ok']), log)
        self.assertEqual(set(result['engines'].values()), {'mxnet'})
        self.assertIn('falling back to MXNet', log)

    @unittest.skipUnless(HAS_CNOCR, 'cnocr not installed')
    def test_shadow_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(ALAS_OCR_BACKEND='shadow', ALAS_OCR_SHADOW_DIR=tmp, ALAS_OCR_SHADOW_REPORT_EVERY='5')
            result, log = run_child(env, sample_files())
            self.assertTrue(all(result['ok']), log)
            self.assertEqual(list(Path(tmp).glob('*/*.npz')), [])
            stats = Path(tmp, 'stats.csv').read_text().splitlines()
            self.assertTrue(stats and all(line.split(',')[4] == '0' for line in stats), stats)

            result, log = run_child(env, sample_files()[:3], mode='shadow-break')
            self.assertTrue(all(result['ok']), log)  # ALAS still gets the MXNet answer
            saved = list(Path(tmp, 'azur_lane').glob('*.npz'))
            self.assertEqual(len(saved), 3)
            import numpy as np
            with np.load(str(saved[0])) as data:
                self.assertEqual(set(str(x) for x in data['onnx_results']), {'X'})
            self.assertIn('differs', log)


if __name__ == '__main__':
    unittest.main()
