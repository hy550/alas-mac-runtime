"""
OCR backend selection for this Mac install, served as `module.ocr.al_ocr` by
.local/ocr_hook/sitecustomize.py. Upstream code keeps importing AlOcr from
module.ocr.al_ocr and gets the class chosen here.

Environment:
    ALAS_OCR_BACKEND   "mxnet" (default) runs the original cnocr/MXNet model.
                       Later phases add "onnx" and "shadow".
    ALAS_OCR_CAPTURE   "1" saves each OCR batch (input images, alphabet and
                       result) under log/ocr_capture/<model>/ for building the
                       golden corpus. Capped by ALAS_OCR_CAPTURE_MAX_MB
                       (default 500) and ALAS_OCR_CAPTURE_MAX_FILES per model
                       (default 5000). ALAS_OCR_CAPTURE_DIR overrides the
                       folder. Capture never changes OCR results.
"""
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np

from module.logger import logger

_REAL_NAME = 'module.ocr._al_ocr_mxnet'
_REAL_PATH = Path(__file__).resolve().with_name('al_ocr.py')
CAPTURE_ROOT = Path(os.environ.get('ALAS_OCR_CAPTURE_DIR', './log/ocr_capture'))


def backend_name():
    return os.environ.get('ALAS_OCR_BACKEND', '').strip().lower() or 'mxnet'


def capture_enabled():
    return os.environ.get('ALAS_OCR_CAPTURE', '').strip() == '1'


def load_real_al_ocr():
    """Import the original module/ocr/al_ocr.py under a private name (no hook recursion)."""
    module = sys.modules.get(_REAL_NAME)
    if module is None:
        spec = importlib.util.spec_from_file_location(_REAL_NAME, str(_REAL_PATH))
        module = importlib.util.module_from_spec(spec)
        sys.modules[_REAL_NAME] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(_REAL_NAME, None)
            raise
    return module


class CaptureWriter:
    """Save OCR batches as small .npz files. Never raises."""

    def __init__(self, root=CAPTURE_ROOT, max_mb=None, max_files=None):
        self.root = Path(root)
        self.max_bytes = int(float(max_mb if max_mb is not None
                                   else os.environ.get('ALAS_OCR_CAPTURE_MAX_MB', 500)) * 2 ** 20)
        self.max_files = int(max_files if max_files is not None
                             else os.environ.get('ALAS_OCR_CAPTURE_MAX_FILES', 5000))
        self._lock = threading.Lock()
        self._counts = {}
        self._bytes = None
        self._seq = 0
        self._full_logged = False

    def _scan(self):
        total, counts = 0, {}
        if self.root.exists():
            for folder in self.root.iterdir():
                if folder.is_dir():
                    files = list(folder.glob('*.npz'))
                    counts[folder.name] = len(files)
                    total += sum(f.stat().st_size for f in files)
        self._bytes, self._counts = total, counts

    def save(self, model, images, alphabet, results):
        try:
            with self._lock:
                if self._bytes is None:
                    self._scan()
                if self._bytes >= self.max_bytes or self._counts.get(model, 0) >= self.max_files:
                    if not self._full_logged:
                        logger.info(f'OCR capture limit reached ({self.root}); not saving more')
                        self._full_logged = True
                    return None
                self._seq += 1
                folder = self.root / model
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / ('%s_%d_%06d.npz' % (time.strftime('%Y%m%d-%H%M%S'), os.getpid(), self._seq))
                arrays = {'img_%03d' % i: np.ascontiguousarray(image, dtype=np.uint8)
                          for i, image in enumerate(images)}
                np.savez_compressed(
                    str(path),
                    model=np.array(model),
                    alphabet=np.array('' if alphabet is None else str(alphabet)),
                    has_alphabet=np.array(alphabet is not None),
                    results=np.array([''.join(r) for r in results]),
                    count=np.array(len(images)),
                    **arrays)
                self._bytes += path.stat().st_size
                self._counts[model] = self._counts.get(model, 0) + 1
                return path
        except Exception as error:  # capture must never break OCR
            logger.warning(f'OCR capture failed: {error}')
            return None


def load_capture(path):
    """Read a capture file back: (model, images, alphabet or None, results)."""
    with np.load(str(path), allow_pickle=False) as data:
        count = int(data['count'])
        images = [data['img_%03d' % i] for i in range(count)]
        alphabet = str(data['alphabet']) if bool(data['has_alphabet']) else None
        return str(data['model']), images, alphabet, [str(r) for r in data['results']]


_writer = None


def _get_writer():
    global _writer
    if _writer is None:
        _writer = CaptureWriter()
    return _writer


def _build_alocr():
    real = load_real_al_ocr()
    backend = backend_name()
    if backend != 'mxnet':
        logger.warning(f'OCR backend "{backend}" is not available yet; using mxnet')
    capture = capture_enabled()
    logger.info(f'OCR backend: mxnet via Mac hook, capture {"on" if capture else "off"}')
    if not capture:
        return real.AlOcr

    class AlOcr(real.AlOcr):
        def atomic_ocr_for_single_lines(self, img_list, cand_alphabet=None):
            result = super().atomic_ocr_for_single_lines(img_list, cand_alphabet)
            name = self._args[5] or os.path.basename(str(self._args[3]))
            _get_writer().save(name, img_list, cand_alphabet, result)
            return result

    # Pickle and repr resolve it as module.ocr.al_ocr.AlOcr, which is this class.
    AlOcr.__qualname__ = AlOcr.__name__ = 'AlOcr'
    AlOcr.__module__ = 'module.ocr.al_ocr'
    return AlOcr


_alocr = None


def __getattr__(name):
    # AlOcr is built on first use so importing this module stays cheap (and testable without cnocr).
    global _alocr
    if name == 'AlOcr':
        if _alocr is None:
            _alocr = _build_alocr()
        return _alocr
    if name.startswith('__'):
        raise AttributeError(name)
    return getattr(load_real_al_ocr(), name)
