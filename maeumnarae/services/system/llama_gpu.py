"""llama.cpp에 내장된 GPU 또는 별도로 배포한 동일 버전의 Vulkan 모듈을 사용한다."""

import ctypes
from functools import lru_cache
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def _register_vulkan(directory):
    # CPU 배포본이 Vulkan 로더에 의존하지 않도록 선택 모듈만 지연 로드한다.
    # ggml 레지스트리가 함수 포인터를 보관하므로 라이브러리도 프로세스 종료까지 유지한다.
    filename = 'ggml-vulkan.dll' if sys.platform == 'win32' else 'libggml-vulkan.so'
    path = directory / filename
    if not path.is_file():
        return None
    from llama_cpp._ggml import libggml

    backend = ctypes.CDLL(str(path))
    backend.ggml_backend_vk_reg.argtypes = []
    backend.ggml_backend_vk_reg.restype = ctypes.c_void_p
    registry = backend.ggml_backend_vk_reg()
    if registry:
        libggml.ggml_backend_register.argtypes = [ctypes.c_void_p]
        libggml.ggml_backend_register.restype = None
        libggml.ggml_backend_register(registry)
    return backend


def gpu_available(runtime):
    try:
        if runtime.llama_supports_gpu_offload():
            return True
        if sys.platform in ('win32', 'linux') and runtime.__version__ == '0.3.35':
            _register_vulkan(Path(runtime.__file__).parent / 'lib')
            return runtime.llama_supports_gpu_offload()
    except (ImportError, OSError, AttributeError, RuntimeError, ValueError):
        pass
    return False
