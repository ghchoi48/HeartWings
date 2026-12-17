"""Local transcription. Only model installation uses the network."""
from functools import partial
import io
import json
from pathlib import Path
import platform
import re
import sys
from tempfile import NamedTemporaryFile

from maeumnarae.core.database import default_database_path
from maeumnarae.services.system.downloads import download_verified, file_matches
from maeumnarae.services.system.http import download_client
from maeumnarae.services.system.tls import ssl_context

RATE = 16000
MAX_SECONDS = 2 * 60 * 60
MAX_AUDIO_BYTES = 128 * 1024 * 1024
SEG = 'https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/resolve/9403a6902bb58e3d5ae8c7e77c3422de279db2e0/'
EMBED = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx'
SPEAKER_FILES = {
    'segmentation.onnx': (SEG + 'model.onnx', 5992913, '220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079'),
    'campplus.onnx': (EMBED, 28281139, 'e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25'),
}
COHERE = 'cohere-transcribe-2.0'
COHERE_NANO = 'cohere-transcribe-2.0-nano'
DEFAULT_MODEL = COHERE_NANO
LEGACY_MODELS = {
    'sensevoice': 'SenseVoice',
    'whisper-turbo': 'Whisper Large-v3 Turbo',
}
MODEL_CHOICES = {
    COHERE: 'Cohere Transcribe 2.0',
    COHERE_NANO: 'Cohere Transcribe 2.0 Nano',
    **LEGACY_MODELS,
}
MODEL_INSTALL_NOTICE = '음성 모델이 설치되지 않았거나 설치 파일을 확인할 수 없습니다. 설정 > AI 탭에서 선택한 모델을 다운로드·설치한 뒤 축어록을 생성해 주세요.'
COHERE_REVISIONS = {
    COHERE: '547f4f99834883cb3ce964a83d538ea476f5ccfb',
    COHERE_NANO: '615e19a1b560ff4da70f1afb44bf6baf183f95f2',
}


def _cohere_files(model, files):
    # The graphs refer to their .onnx.data sidecars by relative filename.
    # Keep each export together, including its own license and attribution.
    base = f'https://huggingface.co/sakurasui/{model}-sherpa-onnx-int8/resolve/{COHERE_REVISIONS[model]}/'
    files = {
        **files,
        'tokens.txt': (207432, '21ab6cd6f8e45f78021764f2e904e66434ff3a82508463a7f0a218eada320899'),
        'LICENSE': (11358, 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
    }
    return {f'{model}/{name}': (base + name, size, digest) for name, (size, digest) in files.items()}


MODEL_FILES = {
    # Retain only the verification metadata for previously installed models.
    'sensevoice': {
        'sensevoice.onnx': (None, 239233841, 'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51'),
        'tokens.txt': (None, 315894, 'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc'),
    },
    'whisper-turbo': {
        'turbo-encoder.int8.onnx': (None, 674716297, 'b02dcdf54f348741e93fe732b67d933c8dcb6735655f710640143081db38878b'),
        'turbo-decoder.int8.onnx': (None, 361080764, '20accd02388482eb3a46bd615631adfdc85e1eb2c7db9ea3f02a40ffe6b81547'),
        'turbo-tokens.txt': (None, 816730, 'b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126'),
    },
    COHERE: _cohere_files(COHERE, {
        'encoder.onnx': (9810832, '667d38fb12725f9bc5f1e3899659752b127ce74843d575306b2ec861554917c7'),
        'encoder.onnx.data': (1997842432, '62fbea08306f13c47fb50c0537d3fecf21e1cd69391b54a07b582a7a182adfb5'),
        'decoder.onnx': (646914, 'f7eebbf5803b4bf586777206ab0ffa5825c2f459f7ca012e9b0ed05e305ca7ea'),
        'decoder.onnx.data': (139661312, 'b58ed114afcb2df6dd40374e6c4ef2bfb89572db10d5ae858a782e947466a5b8'),
        'NOTICE': (1360, '9131d9a05edcde4f327218ada2b8a1e3bd815b1d0eee8e3692a0bf0340698aeb'),
    }),
    COHERE_NANO: _cohere_files(COHERE_NANO, {
        'encoder.onnx': (2434985, 'c4ef6ee9a3f15c99b3ee709de848e1336fc1cc4d64480ab2edae7abecf9bf76c'),
        'encoder.onnx.data': (371791872, '3598ea22525ec29c7a4f59b13833fd98c68efb9df9cb84702de1c848307ddece'),
        'decoder.onnx': (383733, 'ff96a2ed6d20e01e09c5689e8521fab192511cf2c7fdff5bab7d51a001c9e9a4'),
        'decoder.onnx.data': (137154560, '31124db9a39256d88a4ca846cc627ad881b1b3a6a17cc663e660a4abbd5f552e'),
        'NOTICE.md': (1218, '7d8dfc9ec5e9b0a8bd064fb7a6a091c947ee23254aca5bb3bc9a6417d927ec28'),
    }),
}


def _gpu_backends():
    if sys.platform == 'win32':
        return {'vulkan': 'Vulkan', 'd3d12': 'Direct3D 12'}
    if sys.platform == 'linux':
        return {'vulkan': 'Vulkan'}
    if sys.platform == 'darwin':
        # The WebGPU wheel requires Apple Silicon and macOS 14 (Darwin 23).
        if platform.machine() == 'arm64' and int(platform.release().split('.')[0]) >= 23:
            return {'metal': 'Metal', 'coreml': 'Core ML'}
        return {'coreml': 'Core ML'}
    return {}


GPU_BACKENDS = _gpu_backends()
ARM64 = platform.machine().lower() in ('arm64', 'aarch64')
COHERE_UNAVAILABLE = ('Apple Silicon에서 Cohere 모델을 사용하려면 macOS 14 이상이 필요합니다.'
                      if sys.platform == 'darwin' and ARM64 and 'metal' not in GPU_BACKENDS else '')
ACCELERATION_CHOICES = {
    'auto': '자동(권장)',
    **{key: f'GPU ({name})' for key, name in GPU_BACKENDS.items()},
    'cpu': 'CPU',
}
GPU_UNAVAILABLE = '선택한 GPU 가속을 사용할 수 없습니다. 설정 > AI에서 자동(권장) 또는 CPU를 선택해 주세요.'


def _preference(filename, choices, default):
    try:
        value = (model_directory() / filename).read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return default
    return value if value in choices else default


def _save_preference(filename, value):
    directory = model_directory()
    directory.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=directory, mode='w', encoding='utf-8', delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(value)
        temporary.replace(directory / filename)
    finally:
        temporary.unlink(missing_ok=True)


def selected_model(ready: dict[str, bool] | None = None, *, require_installed: bool = False) -> str:
    """Reuse the settings scan or check candidates on demand before transcription."""
    saved = _preference('selected-model.txt', MODEL_CHOICES, None)
    if saved and saved not in LEGACY_MODELS:
        if require_installed:
            require_installed_model(model_directory(), saved)
        return saved

    # Older installations may have no saved preference or refer to a removed model.
    candidates = [saved] if saved else []
    candidates.extend(model for model in MODEL_CHOICES if model != saved)
    for model in candidates:
        if ready is not None:
            if not ready.get(model) or (model in COHERE_REVISIONS and COHERE_UNAVAILABLE):
                continue
        else:
            try:
                require_installed_model(model_directory(), model)
            except ValueError:
                continue
        return model
    if require_installed:
        raise ValueError(COHERE_UNAVAILABLE or MODEL_INSTALL_NOTICE)
    return DEFAULT_MODEL


def select_model(model):
    if model not in MODEL_CHOICES:
        raise ValueError('지원하지 않는 음성 모델입니다.')
    if model in LEGACY_MODELS:
        require_installed_model(model_directory(), model)
    _save_preference('selected-model.txt', model)


def selected_acceleration():
    return _preference('acceleration.txt', ACCELERATION_CHOICES, 'auto')


def select_acceleration(value):
    if value not in ACCELERATION_CHOICES:
        raise ValueError('지원하지 않는 음성 인식 가속 설정입니다.')
    _save_preference('acceleration.txt', value)


def model_directory():
    return default_database_path().parent.parent / 'models' / 'speech-v1'


def _bundle(model):
    if model not in MODEL_FILES:
        raise ValueError('지원하지 않는 음성 모델입니다.')
    if model in COHERE_REVISIONS and COHERE_UNAVAILABLE:
        raise ValueError(COHERE_UNAVAILABLE)
    return {**MODEL_FILES[model], **SPEAKER_FILES}


def delete_model(directory, model):
    """Remove only this model's files; preserve shared speaker models and preferences."""
    if model not in MODEL_CHOICES:
        raise ValueError('지원하지 않는 음성 모델입니다.')
    for name in MODEL_FILES[model]:
        (directory / name).unlink(missing_ok=True)
    if model in COHERE_REVISIONS:
        folder = directory / model
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def installed_models(directory):
    """Verify each model, hashing the shared speaker files only once."""
    def verified(files):
        return all(file_matches(directory / name, size, digest)
                   for name, (_, size, digest) in files.items())

    speakers_ready = verified(SPEAKER_FILES)
    return {model: speakers_ready and verified(files) for model, files in MODEL_FILES.items()}


def install_models(directory, progress=None, model=DEFAULT_MODEL):
    if model in LEGACY_MODELS:
        raise ValueError('기존에 설치한 모델만 사용할 수 있습니다.')
    files = _bundle(model)
    total = sum(size for _, size, _ in files.values())
    completed = 0
    with download_client(timeout=60, context=ssl_context()) as client:
        for name, (url, size, digest) in files.items():
            target = directory / name
            if progress:
                progress('설치 파일 확인 중…', completed / total)
            if file_matches(target, size, digest):
                completed += size
                if progress:
                    progress('설치 파일 확인 중…', completed / total)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            stage = ('화자 분리 모델 다운로드 중…' if name in SPEAKER_FILES
                     else '음성 인식 모델 다운로드 중…')
            if progress:
                progress(stage, completed / total)
            last_report = 0

            def report(received):
                nonlocal last_report
                if received == size:
                    progress('다운로드 파일 확인 중…', (completed + received) / total)
                elif received - last_report >= 1024 * 1024:
                    progress(stage, (completed + received) / total)
                    last_report = received

            download_verified(client, url, target, size, digest, on_progress=report if progress else None)
            completed += size


def decode(content):
    import av
    import numpy as np

    chunks = []
    count = 0
    with av.open(io.BytesIO(content), options={'protocol_whitelist': 'file,pipe'},
                 format=None) as container:
        if not set(container.format.name.split(',')) & {'wav', 'mp3', 'mov', 'm4a'}:
            raise ValueError('WAV, MP3 또는 M4A 파일을 선택해 주세요.')
        converter = av.AudioResampler(format='flt', layout='mono', rate=RATE)
        def append(frames):
            nonlocal count
            for frame in frames:
                count += frame.samples
                if count > MAX_SECONDS * RATE:
                    raise ValueError('2시간 이하 녹음을 선택해 주세요.')
                chunks.append(frame.to_ndarray().reshape(-1))
        for frame in container.decode(audio=0):
            append(converter.resample(frame))
        append(converter.resample(None))
    if not chunks:
        raise ValueError('음성이 없는 파일입니다.')
    return np.concatenate(chunks)


def windows(samples, start, end):
    """Split long turns at the quietest 20 ms near the end of each window."""
    import numpy as np

    while end - start > RATE * 25:
        search = start + RATE * 20
        blocks = samples[search:start + RATE * 25].reshape(-1, RATE // 50)
        cut = search + int(np.argmin(np.mean(blocks * blocks, axis=1))) * (RATE // 50)
        yield start, cut
        start = cut
    if end > start:
        yield start, end


def require_installed_model(directory, model):
    """Validate the selected bundle without downloading or modifying files."""
    files = _bundle(model)
    try:
        ready = all(file_matches(directory / name, size, digest)
                    for name, (_, size, digest) in files.items())
    except OSError as error:
        raise ValueError(MODEL_INSTALL_NOTICE) from error
    if not ready:
        raise ValueError(MODEL_INSTALL_NOTICE)


def _recognizer(engine, directory, model, provider):
    # ARM64 needs direct control of ONNX Runtime's decoder prepacking.
    if provider in ('vulkan', 'd3d12', 'metal') or (model in COHERE_REVISIONS and ARM64):
        from maeumnarae.services.transcription_webgpu import create_recognizer
        return create_recognizer(directory, model, provider)
    if model in COHERE_REVISIONS:
        folder = directory / model
        # These exports map the sherpa no-ITN flag to verbatim transcription.
        recognizer = engine.OfflineRecognizer.from_cohere_transcribe(
            encoder=str(folder / 'encoder.onnx'), decoder=str(folder / 'decoder.onnx'),
            tokens=str(folder / 'tokens.txt'), language='ko', use_itn=False,
            num_threads=2, provider=provider)
    elif model == 'whisper-turbo':
        recognizer = engine.OfflineRecognizer.from_whisper(
            encoder=str(directory / 'turbo-encoder.int8.onnx'),
            decoder=str(directory / 'turbo-decoder.int8.onnx'),
            tokens=str(directory / 'turbo-tokens.txt'),
            language='ko', task='transcribe', num_threads=2, provider=provider)
    elif model == 'sensevoice':
        recognizer = engine.OfflineRecognizer.from_sense_voice(
            model=str(directory / 'sensevoice.onnx'), tokens=str(directory / 'tokens.txt'),
            language='ko', use_itn=True, num_threads=2, provider=provider)
    else:
        raise ValueError('지원하지 않는 음성 모델입니다.')

    def recognize(samples):
        stream = recognizer.create_stream()
        stream.accept_waveform(RATE, samples)
        recognizer.decode_stream(stream)
        return stream.result.text

    return recognize


class _SpeechRecognizer:
    """Switch to CPU once, preserving completed turns on a GPU failure."""

    def __init__(self, engine, directory, model, acceleration, announce):
        self.automatic = acceleration == 'auto'
        self.announce = announce
        self.load = partial(_recognizer, engine, directory, model)
        for provider in (GPU_BACKENDS if self.automatic else (acceleration,)):
            if provider == 'cpu':
                break
            self.announce(provider)
            try:
                self.recognize = self.load(provider)
            except Exception as error:
                if not self.automatic:
                    raise ValueError(GPU_UNAVAILABLE) from error
                continue
            self.provider = provider
            return
        self._use_cpu()

    def _use_cpu(self):
        self.provider = 'cpu'
        self.announce('cpu')
        self.recognize = self.load('cpu')

    @property
    def label(self):
        if self.provider == 'cpu' and self.automatic:
            return 'GPU 사용 불가 · CPU로 전환'
        return ACCELERATION_CHOICES[self.provider]

    def __call__(self, samples):
        if self.provider == 'cpu':
            return self.recognize(samples)
        try:
            return self.recognize(samples)
        except Exception as error:
            if not self.automatic:
                raise ValueError(GPU_UNAVAILABLE) from error
        # Release the failed session and its traceback before loading the CPU model.
        del self.recognize
        self._use_cpu()
        return self.recognize(samples)


def transcribe(content, speakers, directory, progress, model=DEFAULT_MODEL, acceleration='auto', *, on_provider=None):
    if acceleration not in ACCELERATION_CHOICES:
        raise ValueError('지원하지 않는 음성 인식 가속 설정입니다.')

    if not 1 <= speakers <= 12:
        raise ValueError('화자 수는 1~12명입니다.')
    require_installed_model(directory, model)
    import sherpa_onnx as engine
    progress('음원 읽기')
    samples = decode(content)
    progress('화자 분리')
    config = engine.OfflineSpeakerDiarizationConfig(
        segmentation=engine.OfflineSpeakerSegmentationModelConfig(
            pyannote=engine.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(directory / 'segmentation.onnx'))),
        embedding=engine.SpeakerEmbeddingExtractorConfig(model=str(directory / 'campplus.onnx')),
        clustering=engine.FastClusteringConfig(num_clusters=speakers),
        min_duration_on=0.15, min_duration_off=0.3)
    diarizer = engine.OfflineSpeakerDiarization(config)
    def diarization_progress(done, total):
        progress('화자 분리', done / max(1, total))
        return 0
    turns = diarizer.process(samples, callback=diarization_progress).sort_by_start_time()
    if not turns:
        raise ValueError('말소리를 찾을 수 없습니다.')

    def announce(provider):
        if on_provider:
            on_provider(provider)
        progress(f'{ACCELERATION_CHOICES[provider]} 음성 인식 준비 중…')

    recognizer = _SpeechRecognizer(engine, directory, model, acceleration, announce)
    segments = []
    labels = {}
    previous_end = 0
    for index, turn in enumerate(turns):
        progress(f'텍스트 변환 {index + 1}/{len(turns)} · {recognizer.label}', index / len(turns))
        speaker = labels.setdefault(turn.speaker, str(len(labels) + 1))
        for a, b in windows(samples, max(0, round(turn.start * RATE)), min(len(samples), round(turn.end * RATE))):
            text = re.sub(r'<\|[^|]*\|>', '', recognizer(samples[a:b])).strip()
            overlap = a < previous_end or (index + 1 < len(turns) and turns[index + 1].start * RATE < b)
            segments.append(dict(start=a / RATE, end=b / RATE, speaker=speaker, text=text, overlap=bool(overlap)))
        previous_end = max(previous_end, round(turn.end * RATE))
        progress(f'텍스트 변환 {index + 1}/{len(turns)} · {recognizer.label}', (index + 1) / len(turns))
    if not segments:
        raise ValueError('말소리를 찾을 수 없습니다.')
    return segments


def worker():
    if sys.platform == 'win32' and sys.stdout is None:
        import ctypes
        import msvcrt
        import os
        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.restype = ctypes.c_void_p
        sys.stdout = os.fdopen(msvcrt.open_osfhandle(get_handle(-11), os.O_WRONLY), 'w', encoding='utf-8')
        sys.stdin = os.fdopen(msvcrt.open_osfhandle(get_handle(-10), os.O_RDONLY | os.O_BINARY), 'r', encoding='utf-8')
    def send(**event):
        # ensure_ascii keeps the pipe independent of the Windows console encoding.
        print(json.dumps(event), flush=True)
    try:
        content = sys.stdin.buffer.read(MAX_AUDIO_BYTES + 1)
        if len(content) > MAX_AUDIO_BYTES:
            raise ValueError('128MB 이하 녹음을 선택해 주세요.')
        # Pin the model for the duration of a job, including process retries.
        model, acceleration = sys.argv[3:5] if len(sys.argv) == 5 else (selected_model(), selected_acceleration())
        rows = transcribe(content, int(sys.argv[2]), model_directory(),
                          lambda value, fraction=None: send(progress=value, fraction=fraction),
                          model=model, acceleration=acceleration,
                          on_provider=lambda provider: send(provider=provider))
        send(segments=rows)
    except ImportError:
        send(error='음성 변환 구성 요소가 없습니다. 앱을 다시 설치해 주세요.')
    except ValueError as error:
        send(error=str(error) if type(error) is ValueError else '녹음 파일을 읽을 수 없습니다.')
    except Exception:
        send(error='변환에 실패했습니다. 녹음 형식과 모델 설치 상태를 확인해 주세요.')

