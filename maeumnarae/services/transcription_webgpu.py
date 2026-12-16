"""Run the verified speech models with ONNX Runtime in the transcription worker.

sherpa-onnx does not expose WebGPU or the ARM64 Cohere decoder settings.
Speaker separation always stays with sherpa-onnx.
"""
from base64 import b64decode
from itertools import groupby

import kaldi_native_fbank as knf
import numpy as np
import onnxruntime as ort
import onnxruntime_ep_webgpu as webgpu

from maeumnarae.services.transcription import ARM64, COHERE_REVISIONS, RATE


def _cpu_session(path, *, disable_prepacking=False):
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    if disable_prepacking:
        options.add_session_config_entry('session.disable_prepacking', '1')
    return ort.InferenceSession(str(path), sess_options=options, providers=['CPUExecutionProvider'],
                                enable_fallback=False)


def _webgpu_options(options, provider):
    name = webgpu.get_ep_name()
    if name not in ort.get_available_providers():
        ort.register_execution_provider_library('webgpu', webgpu.get_library_path())
    device = next((d for d in ort.get_ep_devices() if d.ep_name == name), None)
    if device is None:
        raise RuntimeError('GPU 장치를 찾을 수 없습니다.')
    # Metal is Dawn's native macOS backend. On Windows select the API
    # explicitly so a Vulkan request never silently becomes Direct3D.
    settings = {'powerPreference': 'high-performance'}
    if provider != 'metal':
        settings['dawnBackendType'] = {'vulkan': 'Vulkan', 'd3d12': 'D3D12'}[provider]
    options.add_provider_for_devices([device], settings)
    return name


def _gpu_session(path, provider):
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.add_session_config_entry('session.record_ep_graph_assignment_info', '1')
    # Automatic retry belongs to the worker. ORT's own retry can print to its
    # stdout (the JSON event pipe) and silently substitute a CPU session.
    if provider == 'coreml':
        name = 'CoreMLExecutionProvider'
        if name not in ort.get_available_providers():
            raise RuntimeError('Core ML을 사용할 수 없습니다.')
        session = ort.InferenceSession(str(path), sess_options=options, providers=[name, 'CPUExecutionProvider'],
                                       enable_fallback=False)
    else:
        name = _webgpu_options(options, provider)
        session = ort.InferenceSession(str(path), sess_options=options, enable_fallback=False)
    if not any(part.ep_name == name and part.get_nodes() for part in session.get_provider_graph_assignment_info()):
        raise RuntimeError('GPU 실행 모듈을 초기화하지 못했습니다.')
    return session


def _frames(extractor, samples):
    extractor.accept_waveform(RATE, samples)
    extractor.input_finished()
    if not extractor.num_frames_ready:
        return None
    return np.stack([extractor.get_frame(i) for i in range(extractor.num_frames_ready)])


def _tokens(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            token, index = line.rstrip('\n').rsplit(' ', 1)
            yield int(index), token


def _best_tokens(scores):
    # Some driver failures return NaNs instead of raising an inference error.
    if not np.isfinite(scores).all():
        raise RuntimeError('음성 인식 연산 결과가 유효하지 않습니다.')
    return scores.argmax(axis=-1)


def _sensevoice(directory, session):
    meta = session.get_modelmeta().custom_metadata_map
    width, stride = int(meta['lfr_window_size']), int(meta['lfr_window_shift'])
    offset = np.fromstring(meta['neg_mean'], dtype=np.float32, sep=',')
    scale = np.fromstring(meta['inv_stddev'], dtype=np.float32, sep=',')
    tokens = dict(_tokens(directory / 'tokens.txt'))
    options = knf.FbankOptions()
    options.mel_opts.num_bins = len(offset) // width
    options.frame_opts.window_type = 'hamming'
    options.frame_opts.dither = 0

    def recognize(samples):
        frames = _frames(knf.OnlineFbank(options), samples * 32768)
        if frames is None:
            return ''
        # Stack seven adjacent frames every six frames, repeating the edges.
        indices = np.arange(0, len(frames), stride)[:, None] + np.arange(width) - width // 2
        stacked = frames[indices.clip(0, len(frames) - 1)].reshape(len(indices), -1)
        logits, = session.run(None, {
            'x': ((stacked + offset) * scale)[None],
            'x_length': np.array([len(stacked)], dtype=np.int32),
            'language': np.array([meta['lang_ko']], dtype=np.int32),
            'text_norm': np.array([meta['with_itn']], dtype=np.int32),
        })
        # Collapse CTC repeats before dropping blanks and the four control tokens.
        ids = [i for i, _ in groupby(_best_tokens(logits[0])) if i != 0]
        return ''.join(tokens[i] for i in ids[4:]).replace('▁', ' ')

    return recognize


def _whisper(directory, encoder):
    meta = encoder.get_modelmeta().custom_metadata_map
    languages = dict(zip(meta['all_language_codes'].split(','), meta['all_language_tokens'].split(','), strict=True))
    prompt = np.array([[meta['sot'], languages['ko'], meta['transcribe'], meta['no_timestamps']]], dtype=np.int64)
    eot = int(meta['eot'])
    tokens = {i: b64decode(token) for i, token in _tokens(directory / 'turbo-tokens.txt')}
    features = knf.WhisperFeatureOptions(dim=int(meta['n_mels']))
    # Keep the token-by-token decoder and its recurrent cache on the CPU.
    decoder = _cpu_session(directory / 'turbo-decoder.int8.onnx')
    cache_shape = (int(meta['n_text_layer']), 1, int(meta['n_text_ctx']), int(meta['n_text_state']))

    def recognize(samples):
        frames = _frames(knf.OnlineWhisperFbank(features), samples)
        if frames is None:
            return ''
        log_mel = np.log10(np.maximum(frames, 1e-10))
        padded = np.zeros((1, features.dim, min(3000, len(frames) + 1000)), dtype=np.float32)
        padded[0, :, :len(frames)] = ((np.maximum(log_mel, log_mel.max() - 8) + 4) / 4).T
        cross_k, cross_v = encoder.run(None, {'mel': padded})
        key = value = np.zeros(cache_shape, dtype=np.float32)
        offset = np.zeros(1, dtype=np.int64)
        current = prompt
        result = bytearray()
        # Match the existing six tokens per second limit on 10 ms frames.
        for _ in range(min(cache_shape[2] // 2, len(frames) * 6 // 100)):
            logits, key, value = decoder.run(None, {
                'tokens': current, 'offset': offset,
                'in_n_layer_self_k_cache': key, 'in_n_layer_self_v_cache': value,
                'n_layer_cross_k': cross_k, 'n_layer_cross_v': cross_v,
            })
            token = int(_best_tokens(logits[0, -1]))
            if token == eot:
                break
            if token < eot:
                result.extend(tokens[token])
            offset += current.shape[1]
            current = np.array([[token]], dtype=np.int64)
        return result.decode('utf-8', errors='replace')

    return recognize


def _cohere_features(samples):
    options = knf.NemoFbankOptions()
    options.num_mel_bins = 128
    extractor = knf.OnlineNemoFbank(options)
    extractor.accept_waveform(RATE, samples)
    extractor.input_finished()
    if extractor.num_frames_ready < 2:
        return None
    frames, _ = extractor.get_frames(0, extractor.num_frames_ready, is_final=True)
    # Center relative to a reference frame so constant log-mel bins stay zero.
    frames -= frames[0]
    frames -= frames.mean(axis=0)
    frames /= frames.std(axis=0, ddof=1) + 1e-5
    if np.max(np.abs(frames)) <= 1:
        return None  # Digital silence can otherwise produce invented speech.
    return frames.T[None]


def _cohere(directory, provider):
    path = directory / 'encoder.onnx'
    encoder = _cpu_session(path) if provider == 'cpu' else _gpu_session(path, provider)
    # ORT 1.28's ARM64 MatMulNBits prepacking can crash or corrupt decoder logits.
    decoder = _cpu_session(directory / 'decoder.onnx', disable_prepacking=ARM64)
    cache_shape = decoder.get_inputs()[1].shape
    vocabulary = dict(_tokens(directory / 'tokens.txt'))
    ids = {piece: index for index, piece in vocabulary.items()}
    # The pinned graphs translate sherpa's nine input tokens to the v2 prompt.
    # <|noitn|> selects verbatim output, keeping fillers and repetitions.
    prompt = np.array([[ids[f'<|{key}|>'] for key in (
        'startofcontext', 'startoftranscript', 'emo:undefined', 'ko', 'ko',
        'pnc', 'noitn', 'notimestamp', 'nodiarize',
    )]], dtype=np.int64)
    eot = ids['<|endoftext|>']

    def recognize(samples):
        mel = _cohere_features(samples)
        if mel is None:
            return ''
        cross_k, cross_v = encoder.run(None, {'mel': mel})
        key = value = np.zeros(cache_shape, dtype=np.float32)
        offset = np.array(0, dtype=np.int64)
        current = prompt
        result = bytearray()
        # Leave room for Korean byte-fallback pieces while bounding repeated output.
        for _ in range(min(cache_shape[-2] - prompt.size, mel.shape[-1] * 12 // 100 + 4)):
            logits, key, value = decoder.run(None, {
                'tokens': current, 'offset': offset, 'self_k': key, 'self_v': value,
                'cross_k': cross_k, 'cross_v': cross_v,
            })
            token = int(_best_tokens(logits[0, -1]))
            if token == eot:
                break
            piece = vocabulary[token]
            if piece.startswith('<0x') and piece.endswith('>'):
                result.append(int(piece[3:-1], 16))
            else:
                result.extend(piece.replace('▁', ' ').encode('utf-8'))
            offset += current.shape[1]
            current = np.array([[token]], dtype=np.int64)
        return result.decode('utf-8', errors='replace')

    return recognize


def create_recognizer(directory, model, provider):
    if model in COHERE_REVISIONS:
        return _cohere(directory / model, provider)
    if model == 'whisper-turbo':
        return _whisper(directory, _gpu_session(directory / 'turbo-encoder.int8.onnx', provider))
    if model == 'sensevoice':
        return _sensevoice(directory, _gpu_session(directory / 'sensevoice.onnx', provider))
    raise ValueError('지원하지 않는 음성 모델입니다.')
