"""Mac-local OCR backend hook for ALAS (see MAC-SETUP.md, "ONNX OCR").

The launcher puts .local/ocr_hook on PYTHONPATH, so Python imports this file at
start-up in every ALAS process. When ALAS_OCR_BACKEND is set to something other
than "mxnet", or ALAS_OCR_CAPTURE is "1", it makes `import module.ocr.al_ocr`
load module/ocr/ocr_backend.py instead. Otherwise it does nothing, and ALAS runs
exactly as upstream. No upstream file is edited.
"""
import os
import sys

TARGET = "module.ocr.al_ocr"
SHIM = "module.ocr.ocr_backend"


def hook_wanted(environ=os.environ):
    backend = environ.get("ALAS_OCR_BACKEND", "").strip().lower()
    capture = environ.get("ALAS_OCR_CAPTURE", "").strip() == "1"
    return (backend not in ("", "mxnet")) or capture


class _AliasLoader:
    def create_module(self, spec):
        import importlib
        return importlib.import_module(SHIM)

    def exec_module(self, module):
        pass


class OcrBackendFinder:
    """Serve module.ocr.al_ocr from module.ocr.ocr_backend."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname != TARGET:
            return None
        from importlib.machinery import ModuleSpec
        return ModuleSpec(fullname, _AliasLoader())


def install():
    if not any(isinstance(finder, OcrBackendFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, OcrBackendFinder())


if hook_wanted():
    install()
