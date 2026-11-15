"""ONNX OCR engine (module/ocr/onnx_ocr.py) and the onnx backend.

tests/ocr/corpus holds OCR batches captured from real ALAS runs on this Mac
(log/ocr_capture, see MAC-SETUP.md) with the answer cnocr/MXNet gave before
MXNet was retired. The ONNX engine has to give exactly the same answer.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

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
    # Only as a reference for the functions copied from cnocr; nothing at runtime needs it.
    import cnocr  # noqa: F401
    HAS_CNOCR = True
except ImportError:
    HAS_CNOCR = False


def model_args(name):
    return dict(model_name='densenet-lite-gru', model_epoch=EPOCH[name], root=f'./bin/cnocr_models/{name}', name=name)


def text_page(lines=3, width=120):
    """White page with `lines` dark bars of text height, like a multi-line crop."""
    page = np.full((lines * 30 + 10, width), 255, np.uint8)
    for i in range(lines):
        page[10 + i * 30:10 + i * 30 + 16, 8 + 5 * i:width - 20] = 0
    return page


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


class LineSplitTest(unittest.TestCase):
    def test_splits_rows_of_text(self):
        from module.ocr.onnx_ocr import line_split
        page = text_page(lines=3)
        lines = line_split(page, blank=True)
        self.assertEqual([box for _, box in lines], [(0, 7, 120, 28), (0, 37, 120, 58), (0, 67, 120, 88)])
        for image, (x1, y1, x2, y2) in lines:
            np.testing.assert_array_equal(image, page[y1:y2, x1:x2])
        self.assertEqual([box for _, box in line_split(page, blank=False)],
                         [(0, 9, 120, 26), (0, 39, 120, 56), (0, 69, 120, 86)])

    def test_single_line_and_blank_page(self):
        from module.ocr.onnx_ocr import line_split
        one = line_split(text_page(lines=1), blank=True)
        self.assertEqual([box for _, box in one], [(0, 7, 120, 28)])
        blank = np.full((40, 60), 255, np.uint8)
        self.assertEqual(line_split(blank), [])
        with self.assertRaises(TypeError):
            line_split('not an image')

    @unittest.skipUnless(HAS_CNOCR, 'cnocr not installed')
    def test_same_as_cnocr(self):
        from cnocr.line_split import line_split as reference
        from module.ocr.onnx_ocr import line_split
        rng = np.random.RandomState(1)
        pages = [text_page(lines=n, width=w) for n in (1, 2, 3, 5) for w in (60, 200)]
        for _ in range(40):
            page = np.full((rng.randint(20, 160), rng.randint(30, 200)), 255, np.uint8)
            for _ in range(rng.randint(0, 6)):
                top = rng.randint(0, page.shape[0] - 4)
                page[top:top + rng.randint(3, 30), rng.randint(0, 20):] = rng.randint(0, 140)
            pages.append(page)
        pages += [np.stack([p, p, p], axis=-1) for p in pages[:6]]
        for page in pages:
            for blank in (True, False):
                mine, theirs = line_split(page, blank=blank), reference(page, blank=blank)
                self.assertEqual([tuple(int(v) for v in box) for _, box in mine],
                                 [tuple(int(v) for v in box) for _, box in theirs])
                for (a, _), (b, _) in zip(mine, theirs):
                    np.testing.assert_array_equal(a, b)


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

    def test_multi_line_ocr(self):
        from module.ocr.onnx_ocr import OnnxOcr, line_split
        page = text_page(lines=2)
        with InCwd():
            ocr = OnnxOcr(**model_args('azur_lane'))
            expected = ocr.atomic_ocr_for_single_lines([line for line, _ in line_split(page)], '0123456789')
            self.assertEqual(len(expected), 2)
            self.assertEqual(ocr.atomic_ocr(page, '0123456789'), expected)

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
files = sys.argv[1:]
out, engines = [], {}
for f in files:
    model, images, alphabet, expected = load_capture(f)
    if model not in engines:
        engines[model] = AlOcr(model_name='densenet-lite-gru', model_epoch=dict(azur_lane=15, cnocr=39)[model],
                               root='./bin/cnocr_models/' + model, name=model)
    got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
    out.append(got == expected)
page = np.full((70, 120), 255, np.uint8)
page[10:26, 8:100] = 0
page[40:56, 8:100] = 0
pages = [len(e.ocr(page)) for e in engines.values()]
info = {m: e.engine_name for m, e in engines.items()}
print(json.dumps(dict(ok=out, engines=info, pages=pages,
                      mxnet_loaded='mxnet' in sys.modules or 'cnocr' in sys.modules)))
'''


def run_child(env_extra, files):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(HOOK), str(ROOT), os.environ.get('PYTHONPATH', '')]),
               ALAS_OCR_CAPTURE='0')
    env.pop('ALAS_OCR_BACKEND', None)
    env.update(env_extra)
    out = subprocess.run([sys.executable, '-c', _CHILD] + [str(f) for f in files],
                         cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    return out.returncode, out.stdout, out.stderr


def child_result(env_extra, files):
    code, stdout, stderr = run_child(env_extra, files)
    if code != 0:
        raise AssertionError(stderr[-3000:])
    # ALAS's logger writes to stdout; the child's last stdout line is its JSON result.
    return json.loads(stdout.strip().splitlines()[-1]), stdout + stderr


def sample_files():
    files = sorted(CORPUS.glob('azur_lane/*.npz'))[:10] + sorted(CORPUS.glob('cnocr/*.npz'))[:5]
    assert files, 'corpus missing'
    return files


@unittest.skipUnless(HAS_ORT, 'onnxruntime not installed')
class BackendModeTest(unittest.TestCase):
    def check_onnx_only(self, result, log):
        self.assertTrue(all(result['ok']), log)
        self.assertEqual(set(result['engines'].values()), {'onnx'})
        self.assertEqual(result['pages'], [2, 2])
        self.assertFalse(result['mxnet_loaded'])
        self.assertIn('OCR backend: onnx', log)

    def test_onnx_mode_does_not_load_mxnet(self):
        result, log = child_result(dict(ALAS_OCR_BACKEND='onnx'), sample_files())
        self.check_onnx_only(result, log)
        self.assertNotIn('is not available', log)

    def test_backend_defaults_to_onnx(self):
        result, log = child_result({}, sample_files())
        self.check_onnx_only(result, log)
        self.assertNotIn('is not available', log)

    def test_retired_backends_use_onnx_with_a_warning(self):
        for name in ('mxnet', 'shadow'):
            result, log = child_result(dict(ALAS_OCR_BACKEND=name), sample_files())
            self.check_onnx_only(result, log)
            self.assertIn(f'OCR backend "{name}" is not available', log)

    def test_missing_model_fails_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(str(ROOT / 'bin' / 'onnx_models' / 'manifest.json'), tmp)  # no .onnx files
            code, stdout, stderr = run_child(dict(ALAS_OCR_BACKEND='onnx', ALAS_ONNX_MODEL_DIR=tmp), sample_files())
        log = stdout + stderr
        self.assertNotEqual(code, 0, log)
        self.assertIn('cannot load in ONNX', log)
        self.assertIn('FileNotFoundError', log)
        self.assertNotIn('falling back', log)
        self.assertNotIn('Loading OCR dependencies', log)  # upstream al_ocr.py (MXNet) was not imported


if __name__ == '__main__':
    unittest.main()
