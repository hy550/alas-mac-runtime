"""Usage: python dev_tools/ocr_onnx/convert.py bin/cnocr_models/<lang>/cnocr-v1.2.0-densenet-lite-gru <epoch> bin/onnx_models/<lang>.onnx

Convert a cnocr 1.2 densenet-lite-gru MXNet checkpoint to ONNX (inference only).

Graph: data (B,1,32,W) float32 in [0,1] -> prob (T*B, C) softmax, T = W//4 rows in
time-major order, exactly like cnocr's load_module (pred_fc + softmax).
"""
import json
import sys
import mxnet as mx
import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

OPSET = 13


def tup(s):
    return [int(v) for v in s.strip('()').split(',') if v.strip()]


def convert(prefix, epoch, out_path):
    sym = json.load(open(prefix + '-symbol.json'))
    _, arg_params, aux_params = mx.model.load_checkpoint(prefix, epoch)
    params = {k: v.asnumpy() for k, v in list(arg_params.items()) + list(aux_params.items())}
    nodes, inits, used = [], [], set()

    def init(name, arr):
        inits.append(numpy_helper.from_array(np.ascontiguousarray(arr), name))
        return name

    def param(name):
        if name not in used:
            used.add(name)
            init(name, params[name].astype(np.float32))
        return name

    N = sym['nodes']
    out_name = {}
    for idx, n in enumerate(N):
        op, name, a = n['op'], n['name'], n.get('attrs', {})
        ins = [out_name.get(i[0], N[i[0]]['name']) for i in n['inputs']]
        if op == 'null':
            out_name[idx] = name
            continue
        y = name
        if op == 'Convolution':
            k, s, p = tup(a['kernel']), tup(a['stride']), tup(a['pad'])
            nodes.append(helper.make_node('Conv', [ins[0], param(ins[1])] + ([] if a.get('no_bias') == 'True' else [param(ins[2])]),
                                          [y], kernel_shape=k, strides=s, pads=p + p,
                                          dilations=tup(a['dilate']), group=int(a['num_group'])))
        elif op == 'BatchNorm':
            assert a['fix_gamma'] == 'False'
            nodes.append(helper.make_node('BatchNormalization', [ins[0]] + [param(x) for x in ins[1:5]], [y],
                                          epsilon=float(a['eps'])))
        elif op == 'Activation':
            assert a['act_type'] == 'relu'
            nodes.append(helper.make_node('Relu', ins[:1], [y]))
        elif op == 'Concat':
            nodes.append(helper.make_node('Concat', ins, [y], axis=int(a['dim'])))
        elif op == 'Pooling':
            assert a['pool_type'] == 'max' and a['pooling_convention'] == 'valid' and tup(a['pad']) == [0, 0]
            nodes.append(helper.make_node('MaxPool', ins[:1], [y], kernel_shape=tup(a['kernel']), strides=tup(a['stride'])))
        elif op == 'Reshape' and name == 'densenet0_reshape0':
            assert a['shape'] == '(0, -3, 0)'
            # MXNet (0, -3, 0): (B, C, H, W) -> (B, C*H, W). Height is fixed at 32, so C*H = 256*2 = 512.
            nodes.append(helper.make_node('Reshape', [ins[0], init(name + '_shape', np.array([0, 512, -1], np.int64))], [y]))
        elif op in ('expand_dims', 'Dropout', 'squeeze'):
            # expand_dims(axis=2) followed by squeeze(axis=2) and inference-time Dropout: identity
            out_name[idx] = ins[0]
            continue
        elif op == 'transpose':
            nodes.append(helper.make_node('Transpose', ins[:1], [y], perm=tup(a['axes'])))
        elif op == 'Reshape' and name.startswith('gru0_reshape'):
            out_name[idx] = None  # parameter plumbing, handled at RNN
            continue
        elif op in ('_rnn_param_concat', '_zeros'):
            out_name[idx] = None
            continue
        elif op == 'RNN':
            assert a['mode'] == 'gru' and a['bidirectional'] == 'True' and a['num_layers'] == '1'
            H = int(a['state_size'])

            def zrh(m):  # MXNet gate order r,z,n -> ONNX z,r,h along axis 0
                r, z, h = np.split(m, 3, axis=0)
                return np.concatenate([z, r, h], axis=0)
            Wd, Rd, Bd = [], [], []
            for d in ('l0', 'r0'):
                Wd.append(zrh(params['gru0_%s_i2h_weight' % d]))
                Rd.append(zrh(params['gru0_%s_h2h_weight' % d]))
                Bd.append(np.concatenate([zrh(params['gru0_%s_i2h_bias' % d]), zrh(params['gru0_%s_h2h_bias' % d])]))
            Wn, Rn, Bn = init('gru_W', np.stack(Wd).astype(np.float32)), init('gru_R', np.stack(Rd).astype(np.float32)), \
                init('gru_B', np.stack(Bd).astype(np.float32))
            nodes.append(helper.make_node('GRU', [ins[0], Wn, Rn, Bn], [name + '_Y'], hidden_size=H,
                                          direction='bidirectional', linear_before_reset=1))
            # Y: (T, 2, B, H) -> (T, B, 2, H) -> (T, B, 2H)
            nodes.append(helper.make_node('Transpose', [name + '_Y'], [name + '_Yt'], perm=[0, 2, 1, 3]))
            nodes.append(helper.make_node('Reshape', [name + '_Yt', init(name + '_shape', np.array([0, 0, -1], np.int64))], [y]))
        elif op == 'Reshape' and name == 'reshape0':
            assert a['shape'] == '(-3, -2)'
            nodes.append(helper.make_node('Reshape', [ins[0], init(name + '_shape', np.array([-1, 2 * 128], np.int64))], [y]))
        elif op == 'FullyConnected':
            nodes.append(helper.make_node('Gemm', [ins[0], param(ins[1]), param(ins[2])], [y], transB=1))
        elif op == 'SoftmaxActivation':
            nodes.append(helper.make_node('Softmax', ins[:1], ['prob'], axis=1))
            break
        else:
            raise NotImplementedError(op + ' ' + name)
        out_name[idx] = y

    graph = helper.make_graph(
        nodes, 'cnocr_densenet_lite_gru',
        [helper.make_tensor_value_info('data', TensorProto.FLOAT, ['batch', 1, 32, 'width'])],
        [helper.make_tensor_value_info('prob', TensorProto.FLOAT, ['seq_x_batch', params['pred_fc_weight'].shape[0]])],
        inits)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', OPSET)], producer_name='alas-ocr-convert')
    model.ir_version = 8  # loadable by onnxruntime >= 1.14
    onnx.checker.check_model(model, full_check=True)
    onnx.save(model, out_path)
    return model


if __name__ == '__main__':
    convert(sys.argv[1], int(sys.argv[2]), sys.argv[3])
    print('wrote', sys.argv[3])
