"""Mac-local OCR backend hook for ALAS (see MAC-SETUP.md, "ONNX OCR").

The launcher puts .local/ocr_hook on PYTHONPATH (.local/alas-env.json), so
Python imports this file at start-up in every ALAS process. It makes
`import module.ocr.al_ocr` load module/ocr/ocr_backend.py (OCR on ONNX Runtime)
instead of upstream's MXNet/cnocr module. No upstream file is edited: without
this folder on PYTHONPATH, ALAS imports module/ocr/al_ocr.py exactly as
upstream, which needs mxnet and cnocr installed.
"""
import sys

TARGET = "module.ocr.al_ocr"
SHIM = "module.ocr.ocr_backend"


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
    if not any(type(finder).__name__ == "OcrBackendFinder" for finder in sys.meta_path):
        sys.meta_path.insert(0, OcrBackendFinder())


install()
