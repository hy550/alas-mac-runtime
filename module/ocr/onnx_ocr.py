"""
cnocr-compatible OCR on ONNX Runtime, for this Mac install (see MAC-SETUP.md).

OnnxOcr has the same constructor and OCR methods as module/ocr/al_ocr.py AlOcr,
and copies its preprocessing, padding, alphabet masking and CTC decoding, so it
returns the same strings. Only the network runs in ONNX Runtime instead of MXNet.
It does not import mxnet or cnocr; `line_split` below is a copy of cnocr's.

Models: bin/onnx_models/<name>.onnx, made by dev_tools/ocr_onnx/convert.py, and
bin/onnx_models/manifest.json, which ties each one to the epoch and SHA-256 of
the cnocr .params file it came from. A mismatch raises OnnxModelMismatch.
"""
import hashlib
import json
import os
import threading

import cv2
import numpy as np

try:
    from module.logger import logger
except ImportError:  # standalone use (conversion tools, tests outside ALAS)
    import logging
    logger = logging.getLogger(__name__)

MODEL_DIR = os.environ.get('ALAS_ONNX_MODEL_DIR', './bin/onnx_models')
IMG_HEIGHT = 32
SEQ_LEN_CMPR_RATIO = 4  # cnocr densenet: one time step per 4 pixels of width


class OnnxModelMismatch(Exception):
    pass


def read_charset(path):
    """Same as cnocr.utils.read_charset: index 0 is the CTC blank, '<space>' means ' '."""
    alphabet = [None]
    with open(path, encoding='utf-8') as fp:
        for line in fp:
            alphabet.append(line.rstrip('\n'))
    try:
        alphabet[alphabet.index('<space>')] = ' '
    except ValueError:
        pass
    return alphabet, {char: idx for idx, char in enumerate(alphabet)}


def ctc_label(p):
    """Same as cnocr.fit.ctc_metrics.CtcMetrics.ctc_label (label ids only)."""
    ret = []
    p1 = [0] + p
    for i, _ in enumerate(p):
        c1, c2 = p1[i], p1[i + 1]
        if c2 == 0 or c2 == c1:
            continue
        ret.append(c2)
    return ret


def line_split(image, split_threshold=0, blank=True):
    """
    Split a multi-line image into rows of text: [[row image, (x1, y1, x2, y2)], ...].

    Copied from cnocr 1.2.x cnocr/line_split.py (Apache License 2.0) so that
    `ocr()` works without cnocr and MXNet installed. Logic unchanged.
    """
    from PIL import Image
    if not isinstance(image, Image.Image):
        if isinstance(image, np.ndarray):
            image = Image.fromarray(image)
        else:
            raise TypeError
    table = [1] * 145 + [0] * (256 - 145)  # dark pixels on a white background count as text
    bn_mat = np.array(image.convert('L').point(table, '1'))
    h, pic_len = bn_mat.shape
    project = np.sum(bn_mat, 1)
    pos = np.where(project <= split_threshold)[0]
    if len(pos) == 0 or pos[0] != 0:
        pos = np.insert(pos, 0, 0)
    if pos[-1] != len(project):
        pos = np.append(pos, len(project))
    diff = np.diff(pos)

    if len(diff) == 0:
        return [[np.array(image), (0, 0, pic_len, h)]]

    width = np.max(diff)
    coordinate = list(zip(pos[:-1], pos[1:]))
    info = list(zip(diff, coordinate))
    info = list(filter(lambda x: x[0] > 10, info))

    split_pos = []
    temp = []
    for pos_info in info:
        if width - 2 <= pos_info[0] <= width:
            if temp:
                split_pos.append(temp.pop(0))
            split_pos.append(pos_info)
        elif pos_info[0] < width - 2:
            temp.append(pos_info)
            if len(temp) > 1:
                s, e = temp[0][1][0], temp[1][1][1]
                if e - s <= width + 2:
                    temp = [(e - s, (s, e))]
                else:
                    split_pos.append(temp.pop(0))
    if temp:
        split_pos.append(temp[0])

    line_res = []
    if blank:  # keep up to 2 px of the blank rows above and below each line
        if len(split_pos) == 1:
            pos_info = split_pos[0][1]
            ymin, ymax = max(0, pos_info[0] - 2), min(h, pos_info[1] + 2)
            return [[np.array(image.crop((0, ymin, pic_len, ymax))), (0, ymin, pic_len, ymax)]]

        length = len(split_pos)
        for i in range(length):
            if i == 0:
                next_info = split_pos[i + 1]
                margin = min(next_info[1][0] - split_pos[i][1][1], 2)
                ymin, ymax = max(0, split_pos[i][1][0] - margin), split_pos[i][1][1] + margin
            elif i == length - 1:
                pre_info = split_pos[i - 1]
                margin = min(split_pos[i][1][0] - pre_info[1][1], 2)
                ymin, ymax = split_pos[i][1][0] - margin, min(h, split_pos[i][1][1] + margin)
            else:
                next_info = split_pos[i + 1]
                pre_info = split_pos[i - 1]
                margin = min(split_pos[i][1][0] - pre_info[1][1], next_info[1][0] - split_pos[i][1][0], 2)
                ymin, ymax = split_pos[i][1][0] - margin, split_pos[i][1][1] + margin
            box = (0, ymin, pic_len, ymax)
            line_res.append([np.array(image.crop(box)), box])
    else:
        for pos_info in split_pos:
            box = (0, pos_info[1][0], pic_len, pos_info[1][1])
            line_res.append([np.array(image.crop(box)), box])
    return line_res


_manifest_cache = {}
_hash_cache = {}


def _sha256(path):
    if path not in _hash_cache:
        digest = hashlib.sha256()
        with open(path, 'rb') as f:
            for block in iter(lambda: f.read(1 << 20), b''):
                digest.update(block)
        _hash_cache[path] = digest.hexdigest()
    return _hash_cache[path]


def _manifest(model_dir):
    if model_dir not in _manifest_cache:
        with open(os.path.join(model_dir, 'manifest.json'), encoding='utf-8') as f:
            _manifest_cache[model_dir] = json.load(f)
    return _manifest_cache[model_dir]


def session_options(ort):
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.inter_op_num_threads = 1
    options.intra_op_num_threads = int(os.environ.get('ALAS_OCR_ORT_THREADS', 2))
    # Input widths vary from call to call, so memory-pattern planning only costs memory.
    # The arena stays on: on the Mac it was faster and used ~70 MB less peak memory.
    options.enable_mem_pattern = False
    options.enable_cpu_mem_arena = os.environ.get('ALAS_OCR_ORT_ARENA', '1') == '1'
    return options


class OnnxOcr:
    # Kept for code that sets AlOcr.CNOCR_CONTEXT; ONNX Runtime here always runs on CPU.
    CNOCR_CONTEXT = 'cpu'
    MODEL_FILE_PREFIX = 'cnocr-v1.2.0'

    def __init__(self, model_name='densenet-lite-gru', model_epoch=None, cand_alphabet=None,
                 root=None, context='cpu', name=None):
        self._args = (model_name, model_epoch, cand_alphabet, root, context, name)
        self._model_loaded = False
        self._lock = threading.Lock()

    # Loading

    def init(self, model_name='densenet-lite-gru', model_epoch=None, cand_alphabet=None,
             root=None, context='cpu', name=None):
        import onnxruntime as ort
        if model_name != 'densenet-lite-gru':
            raise OnnxModelMismatch(f'Only densenet-lite-gru is converted, not {model_name}')
        self._model_dir = root
        lang = name or os.path.basename(os.path.normpath(root))
        entry = _manifest(MODEL_DIR)['models'].get(lang)
        if entry is None:
            raise OnnxModelMismatch(f'No ONNX model for {lang} in {MODEL_DIR}')
        params = os.path.join(root, '%s-%s-%04d.params' % (self.MODEL_FILE_PREFIX, model_name, model_epoch))
        if entry['epoch'] != model_epoch or not os.path.exists(params) \
                or _sha256(params) != entry['source_params_sha256']:
            raise OnnxModelMismatch(f'{lang}: ONNX model was converted from different cnocr weights '
                                    f'({params}); re-run dev_tools/ocr_onnx/convert.py')
        onnx_path = os.path.join(MODEL_DIR, lang + '.onnx')
        if _sha256(onnx_path) != entry['onnx_sha256']:
            raise OnnxModelMismatch(f'{onnx_path} does not match manifest.json')
        self._alphabet, self._inv_alph_dict = read_charset(os.path.join(root, 'label_cn.txt'))
        self._cand_alph_idx = None
        logger.info('Loading OCR model (ONNX): %s' % onnx_path)
        self._session = ort.InferenceSession(onnx_path, sess_options=session_options(ort),
                                             providers=['CPUExecutionProvider'])

    def _ensure_loaded(self):
        if not self._model_loaded:
            with self._lock:
                if not self._model_loaded:
                    self.init(*self._args)
                    self._model_loaded = True

    # Same pipeline as cnocr CnOcr.ocr_for_single_lines with AlOcr's overrides

    def _preprocess_img_array(self, img):
        new_width = int(round(IMG_HEIGHT / img.shape[0] * img.shape[1]))
        img = cv2.resize(img, (new_width, IMG_HEIGHT))
        return np.expand_dims(img, 0).astype('float32') / 255.0

    @staticmethod
    def _pad_arrays(img_list):
        img_widths = [img.shape[2] for img in img_list]
        if len(img_list) <= 1:
            return img_list, img_widths
        max_width = max(img_widths)
        padded = []
        for img in img_list:
            if img.shape[2] < max_width:
                img = np.pad(img, [(0, 0), (0, 0), (0, max_width - img.shape[2])], 'constant', constant_values=0.0)
            padded.append(img)
        return padded, img_widths

    def _predict(self, batch):
        return self._session.run(None, {'data': np.ascontiguousarray(batch, dtype=np.float32)})[0]

    def _gen_line_pred_chars(self, line_prob, img_width, max_img_width):
        class_ids = np.argmax(line_prob, axis=-1)
        class_ids *= np.max(line_prob, axis=-1) > 0.5  # Delete low confidence result
        if img_width < max_img_width:
            end_idx = img_width // SEQ_LEN_CMPR_RATIO
            if end_idx < len(class_ids):
                class_ids[end_idx:] = 0
        prediction = ctc_label(class_ids.tolist())
        alphabet = self._alphabet
        return [alphabet[p] if alphabet[p] != '<space>' else ' ' for p in prediction]

    def _ocr_lines(self, img_list):
        if len(img_list) == 0:
            return []
        img_list = [self._preprocess_img_array(img) for img in img_list]
        batch_size = len(img_list)
        img_list, img_widths = self._pad_arrays(img_list)
        prob = self._predict(np.stack(img_list))
        prob = np.reshape(prob, (-1, batch_size, prob.shape[1]))  # [seq_len, batch, classes]
        if self._cand_alph_idx is not None:
            mask = np.zeros((1, 1, prob.shape[2]), dtype='int8')
            mask[:, :, self._cand_alph_idx] = 1
            prob = prob * mask
        max_width = max(img_widths)
        return [self._gen_line_pred_chars(prob[:, i, :], img_widths[i], max_width) for i in range(batch_size)]

    def _set_cand(self, cand_alphabet):
        if cand_alphabet is None:
            self._cand_alph_idx = None
        else:
            self._cand_alph_idx = sorted([0] + [self._inv_alph_dict[word] for word in cand_alphabet])

    # Public API (same as AlOcr)

    def set_cand_alphabet(self, cand_alphabet):
        self._ensure_loaded()
        self._set_cand(cand_alphabet)

    def ocr_for_single_lines(self, img_list):
        self._ensure_loaded()
        return self._ocr_lines(img_list)

    def ocr_for_single_line(self, img_fp):
        self._ensure_loaded()
        return self._ocr_lines([self._read(img_fp)])[0]

    def ocr(self, img_fp):
        self._ensure_loaded()
        img = self._read(img_fp, color=True)
        if min(img.shape[0], img.shape[1]) < 2:
            return ''
        if img.mean() < 145:
            img = 255 - img
        return self._ocr_lines([line for line, _ in line_split(img, blank=True)])

    def atomic_ocr(self, img_fp, cand_alphabet=None):
        self._ensure_loaded()
        with self._lock:
            self._set_cand(cand_alphabet)
            return self.ocr(img_fp)

    def atomic_ocr_for_single_line(self, img_fp, cand_alphabet=None):
        self._ensure_loaded()
        with self._lock:
            self._set_cand(cand_alphabet)
            return self._ocr_lines([self._read(img_fp)])[0]

    def atomic_ocr_for_single_lines(self, img_list, cand_alphabet=None):
        self._ensure_loaded()
        with self._lock:
            self._set_cand(cand_alphabet)
            return self._ocr_lines(img_list)

    def debug(self, img_list):
        from PIL import Image
        self._ensure_loaded()
        img_list = [(self._preprocess_img_array(img) * 255.0).astype(np.uint8) for img in img_list]
        img_list, _ = self._pad_arrays(img_list)
        Image.fromarray(cv2.hconcat(img_list)[0, :, :]).show()

    @staticmethod
    def _read(img_fp, color=False):
        if isinstance(img_fp, str):
            if not os.path.isfile(img_fp):
                raise FileNotFoundError(img_fp)
            img = cv2.imread(img_fp, cv2.IMREAD_COLOR if color else cv2.IMREAD_GRAYSCALE)
            return cv2.cvtColor(img, cv2.COLOR_BGR2RGB) if color else img
        if isinstance(img_fp, np.ndarray):
            return img_fp
        raise TypeError('Inappropriate argument type.')
