"""Mac OCR backend hook (.local/ocr_hook) and capture writer."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / '.local' / 'ocr_hook'

try:
    import onnxruntime  # noqa: F401
    HAS_ORT = True
except ImportError:
    HAS_ORT = False


def load_hook():
    """Load the hook file by path, leaving sys.meta_path as it was."""
    before = list(sys.meta_path)
    spec = importlib.util.spec_from_file_location('alas_ocr_hook_under_test', str(HOOK / 'sitecustomize.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.meta_path[:] = before
    return module


hook = load_hook()


class HookTest(unittest.TestCase):
    def test_finder_only_claims_al_ocr(self):
        finder = hook.OcrBackendFinder()
        self.assertIsNone(finder.find_spec('module.ocr.ocr'))
        self.assertIsNone(finder.find_spec('module.ocr.al_ocr_x'))
        self.assertIsNotNone(finder.find_spec('module.ocr.al_ocr'))

    def test_install_once(self):
        before = list(sys.meta_path)
        try:
            hook.install()
            hook.install()
            count = sum(type(f).__name__ == 'OcrBackendFinder' for f in sys.meta_path)
            self.assertEqual(count, 1)
        finally:
            sys.meta_path[:] = before

    def test_hook_active_without_flags(self):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(HOOK), str(ROOT), os.environ.get('PYTHONPATH', '')]))
        env.pop('ALAS_OCR_BACKEND', None)
        env.pop('ALAS_OCR_CAPTURE', None)
        code = ('import sys; hooked = any(type(f).__name__ == "OcrBackendFinder" for f in sys.meta_path); '
                'import module.ocr.al_ocr as a, module.ocr.ocr_backend as b; '
                'print(hooked, a is b, b.backend_name(), "mxnet" in sys.modules or "cnocr" in sys.modules)')
        out = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, timeout=60)
        # ALAS's logger writes its banner to stdout; the last line is the result.
        self.assertEqual(out.stdout.strip().splitlines()[-1:], ['True True onnx False'], out.stderr)

    def test_other_names_are_not_served(self):
        import module.ocr.ocr_backend as backend
        with self.assertRaises(AttributeError):
            backend.get_mxnet_context
        self.assertFalse(hasattr(backend, 'load_real_al_ocr'))


class CaptureWriterTest(unittest.TestCase):
    def test_round_trip_and_limits(self):
        from module.ocr.ocr_backend import CaptureWriter, load_capture
        with tempfile.TemporaryDirectory() as tmp:
            writer = CaptureWriter(root=tmp, max_mb=100, max_files=2)
            images = [np.arange(32 * 50, dtype=np.uint8).reshape(32, 50), np.zeros((20, 7), np.uint8)]
            path = writer.save('azur_lane', images, '0123456789', [['1', '2'], []])
            self.assertIsNotNone(path)
            model, loaded, alphabet, results = load_capture(path)
            self.assertEqual(model, 'azur_lane')
            self.assertEqual(alphabet, '0123456789')
            self.assertEqual(results, ['12', ''])
            for a, b in zip(images, loaded):
                np.testing.assert_array_equal(a, b)
            self.assertIsNotNone(writer.save('azur_lane', images, None, [[], []]))
            self.assertIsNone(writer.save('azur_lane', images, None, [[], []]))  # file cap
            self.assertIsNotNone(writer.save('cnocr', images, None, [[], []]))   # per model
            _, _, alphabet, _ = load_capture(sorted(Path(tmp, 'azur_lane').glob('*.npz'))[-1])
            self.assertIsNone(alphabet)

    def test_size_cap_and_errors_never_raise(self):
        from module.ocr.ocr_backend import CaptureWriter
        with tempfile.TemporaryDirectory() as tmp:
            writer = CaptureWriter(root=tmp, max_mb=0, max_files=10)
            self.assertIsNone(writer.save('cnocr', [np.zeros((5, 5), np.uint8)], None, [[]]))
            broken = CaptureWriter(root=os.path.join(tmp, 'file'), max_mb=10, max_files=10)
            Path(tmp, 'file').write_text('not a folder')
            self.assertIsNone(broken.save('cnocr', [np.zeros((5, 5), np.uint8)], None, [[]]))


_CHILD = r'''
import json, sys
import numpy as np
import module.ocr.al_ocr as alias
import module.ocr.ocr_backend as backend
from module.ocr.al_ocr import AlOcr
from module.ocr.onnx_ocr import OnnxOcr
image = np.full((26, 90), 255, np.uint8)
image[5:21, 10:14] = 0
image[5:21, 30:34] = 0
args = dict(model_name='densenet-lite-gru', model_epoch=15, root='./bin/cnocr_models/azur_lane', name='azur_lane')
hooked = AlOcr(**args).atomic_ocr_for_single_lines([image, image[:, :40]], '0123456789')
plain = OnnxOcr(**args).atomic_ocr_for_single_lines([image, image[:, :40]], '0123456789')
print(json.dumps(dict(alias=alias is backend, subclass=issubclass(AlOcr, OnnxOcr),
                      name=AlOcr.__module__ + '.' + AlOcr.__qualname__,
                      same=hooked == plain, hooked=[''.join(r) for r in hooked],
                      mxnet_loaded='mxnet' in sys.modules or 'cnocr' in sys.modules)))
'''


@unittest.skipUnless(HAS_ORT, 'onnxruntime not installed')
class HookEndToEndTest(unittest.TestCase):
    """Runs a real ONNX OCR through the hook in a fresh interpreter."""

    def test_capture_through_hook_matches_plain_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, ALAS_OCR_BACKEND='onnx', ALAS_OCR_CAPTURE='1', ALAS_OCR_CAPTURE_DIR=tmp,
                       PYTHONPATH=os.pathsep.join([str(HOOK), str(ROOT), os.environ.get('PYTHONPATH', '')]))
            out = subprocess.run([sys.executable, '-c', _CHILD], cwd=str(ROOT), env=env,
                                 capture_output=True, text=True, timeout=300)
            self.assertEqual(out.returncode, 0, out.stderr[-3000:])
            result = json.loads(out.stdout.strip().splitlines()[-1])
            self.assertTrue(result['alias'])
            self.assertTrue(result['subclass'])
            self.assertEqual(result['name'], 'module.ocr.al_ocr.AlOcr')
            self.assertTrue(result['same'])
            self.assertFalse(result['mxnet_loaded'])
            files = list(Path(tmp, 'azur_lane').glob('*.npz'))
            self.assertEqual(len(files), 1)
            from module.ocr.ocr_backend import load_capture
            model, images, alphabet, results = load_capture(files[0])
            self.assertEqual((model, alphabet, results), ('azur_lane', '0123456789', result['hooked']))
            self.assertEqual([i.shape for i in images], [(26, 90), (26, 40)])


if __name__ == '__main__':
    unittest.main()
