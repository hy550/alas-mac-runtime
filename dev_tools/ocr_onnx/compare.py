"""Compare cnocr/MXNet with the converted ONNX models on captured ALAS OCR batches.

Usage: python dev_tools/ocr_onnx/compare.py bin/onnx_models azur_lane,cnocr [limit]
Needs mxnet, cnocr, onnxruntime and opencv. Used for the 2026-11-07 conversion
(MXNet 1.9.1 in a Linux venv); see MAC-SETUP.md.
"""
import glob
import os
import sys

import cv2
import numpy as np
import onnxruntime as ort

# DATA holds bin/cnocr_models and log/ocr_capture (the ALAS root by default); a copy of
# the cnocr package may sit there too when running in a separate conversion venv.
DATA = os.environ.get('OCR_CONVERT_DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, DATA)
import mxnet as mx  # noqa: E402
from cnocr.cn_ocr import load_module  # noqa: E402
from cnocr.symbols.crnn import gen_network  # noqa: E402
from cnocr.hyperparams.cn_hyperparams import CnHyperparams  # noqa: E402
from cnocr.utils import read_charset  # noqa: E402
from cnocr.fit.ctc_metrics import CtcMetrics  # noqa: E402

EPOCH = dict(azur_lane=15, azur_lane_jp=20, cnocr=39, jp=125, tw=63)


def load_capture(path):
    with np.load(path, allow_pickle=False) as d:
        n = int(d['count'])
        return [d['img_%03d' % i] for i in range(n)], (str(d['alphabet']) if bool(d['has_alphabet']) else None), \
            [str(r) for r in d['results']]


def preprocess(img):  # module/ocr/al_ocr.py _preprocess_img_array
    new_width = int(round(32 / img.shape[0] * img.shape[1]))
    img = cv2.resize(img, (new_width, 32))
    return np.expand_dims(img, 0).astype('float32') / 255.0


def batch(images):
    arrs = [preprocess(i) for i in images]
    widths = [a.shape[2] for a in arrs]
    if len(arrs) > 1:
        m = max(widths)
        arrs = [np.pad(a, [(0, 0), (0, 0), (0, m - a.shape[2])], 'constant', constant_values=0.0) for a in arrs]
    return np.stack(arrs), widths


def decode(prob, widths, alphabet, inv, cand):
    B = len(widths)
    prob = prob.reshape(-1, B, prob.shape[1])
    if cand is not None:
        idx = sorted([0] + [inv[c] for c in cand])
        mask = np.zeros((1, 1, prob.shape[2]), dtype='int8')
        mask[:, :, idx] = 1
        prob = prob * mask
    out, mx_w = [], max(widths)
    for i in range(B):
        lp = prob[:, i, :]
        ids = np.argmax(lp, axis=-1)
        ids *= np.max(lp, axis=-1) > 0.5
        if widths[i] < mx_w:
            end = widths[i] // 4
            if end < len(ids):
                ids[end:] = 0
        pred, _ = CtcMetrics.ctc_label(ids.tolist())
        out.append(''.join(alphabet[p] if alphabet[p] != '<space>' else ' ' for p in pred))
    return out


class MxRef:
    def __init__(self, name):
        root = os.path.join(DATA, 'bin/cnocr_models', name)
        hp = CnHyperparams()
        hp._loss_type = None
        self.alphabet, self.inv = read_charset(os.path.join(root, 'label_cn.txt'))
        hp._num_classes = len(self.alphabet)
        net, hp = gen_network('densenet-lite-gru', hp, name)
        self.mod = load_module(os.path.join(root, 'cnocr-v1.2.0-densenet-lite-gru'), EPOCH[name], ['data'],
                               [('data', (hp.batch_size, 1, hp.img_height, hp.img_width))], network=net, net_prefix=name)

    def __call__(self, x):
        from collections import namedtuple
        Batch = namedtuple('Batch', ['data'])
        self.mod.forward(Batch([mx.nd.array(x)]), is_train=False)
        return self.mod.get_outputs()[0].asnumpy()


def main(onnx_dir, models, limit=None):
    worst = {}
    for name in models:
        files = sorted(glob.glob(os.path.join(DATA, 'log/ocr_capture', name, '*.npz')))[:limit]
        ref = MxRef(name)
        sess = ort.InferenceSession(os.path.join(onnx_dir, name + '.onnx'), providers=['CPUExecutionProvider'])
        n = mism_mx = mism_cap = mism_capture_vs_mx = 0
        maxdiff = 0.0
        for f in files:
            images, cand, captured = load_capture(f)
            if not images:
                continue
            x, widths = batch(images)
            p_mx = ref(x)
            p_ox = sess.run(None, {'data': x})[0]
            maxdiff = max(maxdiff, float(np.abs(p_mx - p_ox).max()))
            s_mx = decode(p_mx, widths, ref.alphabet, ref.inv, cand)
            s_ox = decode(p_ox, widths, ref.alphabet, ref.inv, cand)
            n += len(images)
            mism_mx += sum(a != b for a, b in zip(s_mx, s_ox))
            mism_cap += sum(a != b for a, b in zip(captured, s_ox))
            mism_capture_vs_mx += sum(a != b for a, b in zip(captured, s_mx))
        worst[name] = maxdiff
        print(f'{name}: {len(files)} batches, {n} lines | max |prob diff| ONNX vs MXNet 1.9 = {maxdiff:.2e} | '
              f'string mismatches: ONNX vs MXNet {mism_mx}, ONNX vs Mac capture {mism_cap}, '
              f'MXNet1.9 vs Mac capture {mism_capture_vs_mx}', flush=True)
    return worst


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2].split(','), int(sys.argv[3]) if len(sys.argv) > 3 else None)
