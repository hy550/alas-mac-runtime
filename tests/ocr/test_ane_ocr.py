"""Apple Neural Engine OCR engine (module/ocr/ane_ocr.py) and ALAS_OCR_BACKEND=ane."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / '.local' / 'ocr_hook'
CORPUS = Path(__file__).resolve().parent / 'corpus'
ANE_DIR = ROOT / 'bin' / 'ane_models'
EPOCH = dict(azur_lane=15, azur_lane_jp=20, cnocr=39, jp=125, tw=63)
HAS_ANE = (ANE_DIR / 'libalas_ane_vision.dylib').is_file()


def model_args(name):
    return dict(model_name='densenet-lite-gru', model_epoch=EPOCH[name], root=f'./bin/cnocr_models/{name}', name=name)


class InCwd:
    def __enter__(self):
        self.old = os.getcwd()
        os.chdir(str(ROOT))

    def __exit__(self, *exc):
        os.chdir(self.old)


@unittest.skipUnless(HAS_ANE, 'ANE models / libalas_ane_vision.dylib not built')
class AneOcrTest(unittest.TestCase):
    def test_mlcomputeplan_maps_to_neural_engine(self):
        from module.ocr.ane_ocr import verify_ane_plan
        with InCwd():
            for name in ('azur_lane', 'cnocr'):
                plan = verify_ane_plan(f'./bin/ane_models/{name}.mlmodelc')
                self.assertGreater(plan['ane'], 30, plan)
                self.assertEqual(plan['gpu'], 0, plan)
                self.assertEqual(plan['cpu'], 0, plan)

    def test_corpus_matches_golden_100_percent(self):
        from module.ocr.ane_ocr import AneOcr, ane_neural_footprint_mb
        from module.ocr.ocr_backend import load_capture
        files = sorted(CORPUS.glob('*/*.npz'))
        self.assertGreater(len(files), 100)
        engines, wrong = {}, []
        with InCwd():
            for path in files:
                model, images, alphabet, expected = load_capture(path)
                if model not in engines:
                    engines[model] = AneOcr(**model_args(model))
                got = [''.join(r) for r in engines[model].atomic_ocr_for_single_lines(images, alphabet)]
                if got != expected:
                    wrong.append((path.name, expected, got))
            nf_mb = ane_neural_footprint_mb()
        self.assertEqual(wrong, [])
        self.assertGreater(nf_mb, 1.0)

    def test_api_shapes_and_multiline(self):
        from module.ocr.ane_ocr import AneOcr
        from module.ocr.onnx_ocr import line_split
        image = np.full((26, 90), 255, np.uint8)
        image[5:21, 10:14] = 0
        page = np.full((70, 120), 255, np.uint8)
        page[10:26, 8:100] = 0
        page[40:56, 8:100] = 0
        with InCwd():
            ocr = AneOcr(**model_args('azur_lane'))
            self.assertEqual(ocr.atomic_ocr_for_single_lines([], '0123456789'), [])
            lines = ocr.atomic_ocr_for_single_lines([image, image[:, :40]], '0123456789')
            self.assertEqual(ocr.atomic_ocr_for_single_line(image, '0123456789'), lines[0])
            expected = ocr.atomic_ocr_for_single_lines([l for l, _ in line_split(page)], '0123456789')
            self.assertEqual(len(expected), 2)
            self.assertEqual(ocr.atomic_ocr(page, '0123456789'), expected)

    def test_wrong_weights_refused(self):
        from module.ocr.ane_ocr import AneModelMismatch, AneOcr
        with InCwd():
            args = model_args('azur_lane')
            args['model_epoch'] = 14
            with self.assertRaises(AneModelMismatch):
                AneOcr(**args).ocr_for_single_lines([])

    def test_hook_selects_ane_backend(self):
        files = sorted(CORPUS.glob('azur_lane/*.npz'))[:5] + sorted(CORPUS.glob('cnocr/*.npz'))[:3]
        code = (
            'import json, sys\n'
            'from module.ocr.al_ocr import AlOcr\n'
            'from module.ocr.ocr_backend import load_capture\n'
            'from module.ocr.ane_ocr import ane_neural_footprint_mb\n'
            'ok, engines = [], {}\n'
            'for f in sys.argv[1:]:\n'
            '    m, imgs, alph, exp = load_capture(f)\n'
            '    if m not in engines:\n'
            '        engines[m] = AlOcr(model_name="densenet-lite-gru", model_epoch=dict(azur_lane=15, cnocr=39)[m],\n'
            '                           root="./bin/cnocr_models/" + m, name=m)\n'
            '    got = ["".join(r) for r in engines[m].atomic_ocr_for_single_lines(imgs, alph)]\n'
            '    ok.append(got == exp)\n'
            'print(json.dumps(dict(ok=ok, engines={k: v.engine_name for k, v in engines.items()},\n'
            '                      neural_mb=ane_neural_footprint_mb(),\n'
            '                      mxnet_loaded="mxnet" in sys.modules or "cnocr" in sys.modules)))\n'
        )
        env = dict(os.environ, ALAS_OCR_BACKEND='ane', ALAS_OCR_CAPTURE='0',
                   PYTHONPATH=os.pathsep.join([str(HOOK), str(ROOT), os.environ.get('PYTHONPATH', '')]))
        out = subprocess.run([sys.executable, '-c', code] + [str(f) for f in files],
                             cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        res = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertTrue(all(res['ok']), out.stdout)
        self.assertEqual(set(res['engines'].values()), {'ane'})
        self.assertGreater(res['neural_mb'], 1.0)
        self.assertFalse(res['mxnet_loaded'])
        self.assertIn('OCR backend: ane via Mac hook', out.stdout + out.stderr)


if __name__ == '__main__':
    unittest.main()
