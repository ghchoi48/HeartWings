"""설치할 때만 네트워크를 사용하는 로컬 언어 모델."""

from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock

from maeumnarae.core.database import default_database_path
from maeumnarae.services.system.downloads import file_matches
from maeumnarae.services.system.http import download_client
from maeumnarae.services.system.llama_gpu import gpu_available
from maeumnarae.services.system.model_files import install_files, read_preference, save_preference
from maeumnarae.services.system.tls import ssl_context


@dataclass(frozen=True)
class Model:
    name: str
    repository: str
    quantization: str
    revision: str
    size: int
    sha256: str
    license_file: tuple[str, int, str] | None = None

    @property
    def source(self):
        return f'https://huggingface.co/{self.repository}'

    @property
    def filename(self):
        stem = self.repository.split('/')[-1].removesuffix('-GGUF')
        return f'{stem}-{self.quantization}.gguf'

    @property
    def files(self):
        base = f'{self.source}/resolve/{self.revision}/'
        return {
            'LICENSE': self.license_file or (
                base + 'LICENSE', 11544, '5de36594c10839788a8c589443a8ef9d8b8d17c65a1b5807206ae037fc36c6bd'),
            self.filename: (base + self.filename, self.size, self.sha256),
        }


FAST = Model('Qwen3-4B', 'Qwen/Qwen3-4B-GGUF', 'Q4_K_M', 'bc640142c66e1fdd12af0bd68f40445458f3869b',
             2497280256, '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5')
QUALITY = Model('Qwen3-8B', 'Qwen/Qwen3-8B-GGUF', 'Q4_K_M', '7c41481f57cb95916b40956ab2f0b139b296d974',
                5027783488, 'd98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785')
GEMMA = Model(
    'Gemma 4 E2B', 'ggml-org/gemma-4-E2B-it-GGUF', 'Q4_0', '2a8538c2e2d4687953a86c422c7c623cfd022880',
    2841481184, '8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52',
    # ggml-org 저장소는 라이선스 종류만 표시하므로 Apache에서 원문을 받는다.
    license_file=('https://www.apache.org/licenses/LICENSE-2.0.txt', 11358,
                  'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
)
GEMMA_E4B = Model(
    'Gemma 4 E4B', 'ggml-org/gemma-4-E4B-it-GGUF', 'Q4_0', '8903cb408c7df39cde2ed15fac397e6d7be92951',
    4590807392, 'a555b900214b477d8880e7832e0b8925e139b0159640036b09fe472b6f2097f2',
    license_file=GEMMA.license_file,
)
MODELS = {model.name: model for model in (FAST, QUALITY, GEMMA, GEMMA_E4B)}
CONTEXT_SIZE = 8192
ACCELERATION_CHOICES = {'auto': '자동(권장)', 'gpu': 'GPU', 'cpu': 'CPU'}
GPU_UNAVAILABLE = ('언어 모델 GPU 가속을 사용할 수 없습니다. 그래픽 드라이버와 여유 메모리를 확인하거나 '
                   '설정 > AI > 언어 모델에서 자동(권장) 또는 CPU를 선택해 주세요.')
INSTALL_NOTICE = '설정 > AI > 언어 모델(LLM)에서 모델을 설치하거나 설치 파일을 검사해 주세요.'
_lock = Lock()


class LanguageModelError(Exception):
    """입력 본문이나 내부 예외를 포함하지 않는 사용자 안내."""


def model_directory():
    return default_database_path().parent.parent / 'models' / 'llm-v1'


def selected_model():
    return read_preference(model_directory() / 'selected-model.txt', MODELS, None)


def selected_acceleration():
    return read_preference(model_directory() / 'acceleration.txt', ACCELERATION_CHOICES, 'auto')


def select_acceleration(value):
    if value not in ACCELERATION_CHOICES:
        raise ValueError('지원하지 않는 언어 모델 가속 설정입니다.')
    save_preference(model_directory() / 'acceleration.txt', value)


def thinking_enabled():
    return read_preference(model_directory() / 'thinking.txt', ('on', 'off'), 'off') == 'on'


def set_thinking(enabled):
    save_preference(model_directory() / 'thinking.txt', 'on' if enabled else 'off')


@contextmanager
def _exclusive():
    # 다른 창의 모델 삭제·교체 및 동시에 여러 모델을 메모리에 올리는 일을 막는다.
    if not _lock.acquire(blocking=False):
        raise LanguageModelError('언어 모델을 사용 중입니다. 진행 중인 작업을 마친 뒤 다시 시도해 주세요.')
    try:
        yield
    finally:
        _lock.release()


def _verified(model):
    folder = model_directory() / model.name
    return all(file_matches(folder / name, size, digest) for name, (_, size, digest) in model.files.items())


def installed_models():
    """목록은 파일 유무와 크기만 확인한다. 설치·선택·실행 전에는 SHA-256까지 검증한다."""
    def present(model):
        folder = model_directory() / model.name
        return all((folder / name).is_file() and (folder / name).stat().st_size == size
                   for name, (_, size, _) in model.files.items())

    return {name: present(model) for name, model in MODELS.items()}


def install_and_select(name, progress=None, cancelled=None) -> bool:
    model = MODELS[name]
    directory = model_directory()
    with _exclusive(), download_client(timeout=120, context=ssl_context()) as client:
        downloaded = install_files(client, directory / name, model.files, lambda _: '언어 모델 다운로드 중…',
                                   progress, cancelled)
        if cancelled and cancelled.is_set():
            raise InterruptedError
        save_preference(directory / 'selected-model.txt', name)
        return downloaded


def delete_model(name):
    model = MODELS[name]
    folder = model_directory() / name
    with _exclusive():
        for filename in model.files:
            (folder / filename).unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


@contextmanager
def open_model(name, *, acceleration=None, on_device=None):
    """검증한 로컬 파일만 열고, 요청이 끝나면 대화 문맥과 메모리를 반납한다."""
    model = MODELS[name]
    with _exclusive():
        try:
            ready = _verified(model)
        except OSError:
            ready = False
        if not ready:
            raise LanguageModelError(INSTALL_NOTICE)
        try:
            import llama_cpp
        except (ImportError, OSError, RuntimeError):
            raise LanguageModelError('언어 모델 실행 모듈을 불러오지 못했습니다. 프로그램 설치를 확인해 주세요.') from None
        path = model_directory() / name / model.filename
        mode = acceleration if acceleration is not None else selected_acceleration()
        gpu = mode != 'cpu' and gpu_available(llama_cpp)
        if mode == 'gpu' and not gpu:
            raise LanguageModelError(GPU_UNAVAILABLE)

        def load(use_gpu):
            if on_device:
                on_device('GPU' if use_gpu else 'CPU')
            # CPU 모드에서는 GPU 레이어뿐 아니라 장치 선택과 KV 캐시 가속도 끈다.
            options = {'n_gpu_layers': -1} if use_gpu else {
                'n_gpu_layers': 0, 'split_mode': llama_cpp.LLAMA_SPLIT_MODE_NONE, 'main_gpu': -1,
                'offload_kqv': False, 'op_offload': False,
            }
            return llama_cpp.Llama(model_path=str(path), n_ctx=CONTEXT_SIZE, verbose=False, **options)

        try:
            engine = load(gpu)
        except InterruptedError:
            raise
        except (ValueError, RuntimeError, OSError, MemoryError):
            if not gpu:
                raise
            if mode == 'gpu':
                raise LanguageModelError(GPU_UNAVAILABLE) from None
            engine = None
        if engine is None:
            # 실패한 생성자의 예외와 GPU 자원을 먼저 해제한다.
            engine = load(False)
        try:
            yield engine
        finally:
            engine.close()
