"""같은 llama.cpp 버전의 공식 wheel에서 선택형 Vulkan 실행 모듈만 준비한다."""

import hashlib
from importlib.metadata import distribution
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


VERSION = '0.3.35'
WHEELS = {
    'win32': ('win_amd64', 'ggml-vulkan.dll',
              'fa06c0c184801410be1ffdcc32cf5b57d92b23a6dff9e90e5870dea8710a233c',
              '543bcdc7652d12f19dd7a45f3633775e5d487df6efff6344403bfaf6861f50c9'),
    'linux': ('manylinux2014_x86_64.manylinux_2_17_x86_64', 'libggml-vulkan.so',
              '0acc0e07b9b607ce73da10eec7aea53838f7e540c5c43bddd805afb1892b45ea',
              'e52c327995015426bfc3cd66892fc42a0834e7e4b271c35490aa455717891a58'),
}


def prepare(directory=None):
    if sys.platform not in WHEELS or platform.machine().lower() not in ('amd64', 'x86_64'):
        return None
    runtime = distribution('llama-cpp-python')
    if runtime.version != VERSION:
        raise RuntimeError('Vulkan 모듈과 llama-cpp-python의 버전을 확인하세요.')
    tag, library, wheel_hash, library_hash = WHEELS[sys.platform]
    installed = Path(runtime.locate_file('llama_cpp/lib')) / library
    target = directory / library if directory else installed
    for path in (installed, target):
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == library_hash:
            return path
    wheel = f'llama_cpp_python-{VERSION}-py3-none-{tag}.whl'
    url = f'https://github.com/abetlen/llama-cpp-python/releases/download/v{VERSION}-vulkan/{wheel}'
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        subprocess.run([sys.executable, '-m', 'pip', 'download', '--no-deps', '--no-index',
                        '--dest', folder, f'{url}#sha256={wheel_hash}'], check=True)
        with ZipFile(Path(folder) / wheel) as archive:
            data = archive.read('llama_cpp/lib/' + library)
        if hashlib.sha256(data).hexdigest() != library_hash:
            raise RuntimeError('Vulkan 모듈의 SHA-256이 일치하지 않습니다.')
        partial = Path(folder) / library
        partial.write_bytes(data)
        partial.replace(target)
    return target


if __name__ == '__main__':
    print(prepare() or '별도 Vulkan 실행 모듈이 필요하지 않은 플랫폼입니다.')
