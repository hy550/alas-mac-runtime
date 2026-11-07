"""
OCR backend selection for this Mac install, served as `module.ocr.al_ocr` by
.local/ocr_hook/sitecustomize.py. Upstream code keeps importing AlOcr from
module.ocr.al_ocr and gets the class chosen here.

Environment:
    ALAS_OCR_BACKEND   "mxnet" (default) runs the original cnocr/MXNet model.
                       "onnx" runs module/ocr/onnx_ocr.py on ONNX Runtime. If
                       onnxruntime or a model file is missing or does not match
                       bin/onnx_models/manifest.json, that model falls back to
                       MXNet and a warning is logged.
                       "shadow" answers with MXNet, also runs ONNX on the same
                       images, and records any difference under log/ocr_shadow/.
    ALAS_OCR_SHADOW_SAMPLE  shadow mode compares 1 in N batches (default 1, all).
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
SHADOW_ROOT = Path(os.environ.get('ALAS_OCR_SHADOW_DIR', './log/ocr_shadow'))
BACKENDS = ('mxnet', 'onnx', 'shadow')


def backend_name():
    return os.environ.get('ALAS_OCR_BACKEND', '').strip().lower() or 'mxnet'


def capture_enabled():
    return os.environ.get('ALAS_OCR_CAPTURE', '').strip() == '1'


def shadow_sample():
    try:
        return max(1, int(os.environ.get('ALAS_OCR_SHADOW_SAMPLE', 1)))
    except ValueError:
        return 1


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


def model_name_of(args):
    """Model name from AlOcr constructor args (model_name, epoch, cand, root, context, name)."""
    return args[5] or os.path.basename(os.path.normpath(str(args[3])))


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

    def save(self, model, images, alphabet, results, **extra):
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
                arrays.update({key: np.array(value) for key, value in extra.items()})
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


_writers = {}


def _get_writer(kind='capture'):
    if kind not in _writers:
        if kind == 'capture':
            _writers[kind] = CaptureWriter()
        else:
            _writers[kind] = CaptureWriter(SHADOW_ROOT, max_mb=os.environ.get('ALAS_OCR_SHADOW_MAX_MB', 100))
    return _writers[kind]


def _onnx_class():
    from module.ocr.onnx_ocr import OnnxOcr
    return OnnxOcr


class ShadowStats:
    """Per-model counters for shadow mode, logged every `every` comparisons."""

    def __init__(self, every=200):
        self.every = every
        self.lock = threading.Lock()
        self.data = {}

    def add(self, model, same, mx_ms, onnx_ms, lines):
        with self.lock:
            s = self.data.setdefault(model, dict(batches=0, differ=0, lines=0, mx_ms=0.0, onnx_ms=0.0))
            s['batches'] += 1
            s['differ'] += 0 if same else 1
            s['lines'] += lines
            s['mx_ms'] += mx_ms
            s['onnx_ms'] += onnx_ms
            if s['batches'] % self.every == 0:
                self.report(model, s)

    @staticmethod
    def report(model, s):
        n = max(s['batches'], 1)
        line = (f'OCR shadow {model}: {s["batches"]} batches, {s["differ"]} differ, '
                f'mxnet {s["mx_ms"] / n:.2f} ms, onnx {s["onnx_ms"] / n:.2f} ms per batch')
        logger.info(line)
        try:
            SHADOW_ROOT.mkdir(parents=True, exist_ok=True)
            with open(SHADOW_ROOT / 'stats.csv', 'a', encoding='utf-8') as f:
                f.write('%s,%d,%s,%d,%d,%d,%.3f,%.3f\n' % (
                    time.strftime('%Y-%m-%d %H:%M:%S'), os.getpid(), model, s['batches'], s['differ'],
                    s['lines'], s['mx_ms'] / n, s['onnx_ms'] / n))
        except OSError:
            pass


_shadow_stats = ShadowStats(every=int(os.environ.get('ALAS_OCR_SHADOW_REPORT_EVERY', 200)))


def _build_mxnet(real, capture):
    if not capture:
        return real.AlOcr

    class AlOcr(real.AlOcr):
        def atomic_ocr_for_single_lines(self, img_list, cand_alphabet=None):
            result = super().atomic_ocr_for_single_lines(img_list, cand_alphabet)
            _get_writer().save(model_name_of(self._args), img_list, cand_alphabet, result)
            return result

    return AlOcr


def _build_shadow(real, capture):
    sample = shadow_sample()

    class AlOcr(real.AlOcr):
        _shadow = None
        _shadow_failed = False
        _shadow_calls = 0

        def _shadow_engine(self):
            if self._shadow is None and not self._shadow_failed:
                try:
                    shadow = _onnx_class()(*self._args)
                    shadow._ensure_loaded()
                    self._shadow = shadow
                except Exception as error:
                    self._shadow_failed = True
                    logger.warning(f'OCR shadow disabled for {model_name_of(self._args)}: '
                                   f'{type(error).__name__}: {error}')
            return self._shadow

        def atomic_ocr_for_single_lines(self, img_list, cand_alphabet=None):
            start = time.perf_counter()
            result = super().atomic_ocr_for_single_lines(img_list, cand_alphabet)
            mx_ms = (time.perf_counter() - start) * 1000
            model = model_name_of(self._args)
            if capture:
                _get_writer().save(model, img_list, cand_alphabet, result)
            self._shadow_calls += 1
            if len(img_list) and (self._shadow_calls - 1) % sample == 0:
                self._compare(model, img_list, cand_alphabet, result, mx_ms)
            return result

        def _compare(self, model, img_list, cand_alphabet, result, mx_ms):
            # Shadow work must never change or break the answer ALAS gets.
            try:
                shadow = self._shadow_engine()
                if shadow is None:
                    return
                start = time.perf_counter()
                other = shadow.atomic_ocr_for_single_lines(img_list, cand_alphabet)
                onnx_ms = (time.perf_counter() - start) * 1000
                mine = [''.join(r) for r in result]
                theirs = [''.join(r) for r in other]
                same = mine == theirs
                if not same:
                    diff = [(a, b) for a, b in zip(mine, theirs) if a != b]
                    logger.warning(f'OCR shadow {model} differs: {diff[:5]} (mxnet, onnx)')
                    _get_writer('shadow').save(model, img_list, cand_alphabet, result,
                                               onnx_results=np.array(theirs))
                _shadow_stats.add(model, same, mx_ms, onnx_ms, len(img_list))
            except Exception as error:
                logger.warning(f'OCR shadow failed for {model}: {type(error).__name__}: {error}')

    return AlOcr


def _build_onnx(real_loader, capture):
    """ONNX first, MXNet (loaded only if needed) when ONNX cannot load this model."""

    class AlOcr:
        CNOCR_CONTEXT = 'cpu'

        def __init__(self, model_name='densenet-lite-gru', model_epoch=None, cand_alphabet=None,
                     root=None, context='cpu', name=None):
            self._args = (model_name, model_epoch, cand_alphabet, root, context, name)
            self._impl = None
            self._lock = threading.Lock()

        def _engine(self):
            if self._impl is None:
                with self._lock:
                    if self._impl is None:
                        self._impl = self._load()
            return self._impl

        def _load(self):
            model = model_name_of(self._args)
            try:
                impl = _onnx_class()(*self._args)
                impl._ensure_loaded()
                return impl
            except Exception as error:
                logger.warning(f'OCR model {model} cannot use ONNX ({type(error).__name__}: {error}); '
                               f'falling back to MXNet')
            real = real_loader()
            real.AlOcr.CNOCR_CONTEXT = AlOcr.CNOCR_CONTEXT
            return real.AlOcr(*self._args)

        @property
        def engine_name(self):
            impl = self._engine()
            return 'onnx' if type(impl).__name__ == 'OnnxOcr' else 'mxnet'

        def atomic_ocr_for_single_lines(self, img_list, cand_alphabet=None):
            result = self._engine().atomic_ocr_for_single_lines(img_list, cand_alphabet)
            if capture:
                _get_writer().save(model_name_of(self._args), img_list, cand_alphabet, result)
            return result

        def atomic_ocr_for_single_line(self, img_fp, cand_alphabet=None):
            return self._engine().atomic_ocr_for_single_line(img_fp, cand_alphabet)

        def atomic_ocr(self, img_fp, cand_alphabet=None):
            return self._engine().atomic_ocr(img_fp, cand_alphabet)

        def ocr_for_single_lines(self, img_list):
            return self._engine().ocr_for_single_lines(img_list)

        def ocr_for_single_line(self, img_fp):
            return self._engine().ocr_for_single_line(img_fp)

        def ocr(self, img_fp):
            return self._engine().ocr(img_fp)

        def set_cand_alphabet(self, cand_alphabet):
            return self._engine().set_cand_alphabet(cand_alphabet)

        def debug(self, img_list):
            return self._engine().debug(img_list)

    return AlOcr


def _build_alocr():
    backend = backend_name()
    if backend not in BACKENDS:
        logger.warning(f'Unknown OCR backend "{backend}"; using mxnet')
        backend = 'mxnet'
    capture = capture_enabled()
    extra = f', 1 in {shadow_sample()} batches compared' if backend == 'shadow' else ''
    logger.info(f'OCR backend: {backend} via Mac hook, capture {"on" if capture else "off"}{extra}')
    if backend == 'onnx':
        cls = _build_onnx(load_real_al_ocr, capture)
    elif backend == 'shadow':
        cls = _build_shadow(load_real_al_ocr(), capture)
    else:
        cls = _build_mxnet(load_real_al_ocr(), capture)
    if cls is not getattr(sys.modules.get(_REAL_NAME), 'AlOcr', None):
        # Pickle and repr resolve it as module.ocr.al_ocr.AlOcr, which is this class.
        cls.__qualname__ = cls.__name__ = 'AlOcr'
        cls.__module__ = 'module.ocr.al_ocr'
    return cls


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
    if backend_name() == 'onnx' and name == 'get_mxnet_context':
        return lambda: 'cpu'
    return getattr(load_real_al_ocr(), name)
