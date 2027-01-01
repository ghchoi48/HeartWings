"""음성·언어 모델의 로컬 설정과 검증된 묶음 설치."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from maeumnarae.services.system.downloads import download_verified, file_matches


def read_preference(path: Path, choices, default):
    try:
        value = path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return default
    return value if value in choices else default


def save_preference(path: Path, value: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(value)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def install_files(client, directory, files, stage_for, progress=None, cancelled=None) -> bool:
    """기존 파일도 진행률에 포함하고, 새로 다운로드한 파일이 있는지 반환한다."""
    total = sum(size for _, size, _ in files.values())
    completed = 0
    downloaded = False
    for name, (url, size, digest) in files.items():
        if cancelled and cancelled.is_set():
            raise InterruptedError
        target = directory / name
        if progress:
            progress('설치 파일 확인 중…', completed / total)
        if file_matches(target, size, digest):
            completed += size
            if progress:
                progress('설치 파일 확인 중…', completed / total)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = stage_for(name)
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

        download_verified(client, url, target, size, digest, on_progress=report if progress else None,
                          cancelled=cancelled)
        downloaded = True
        completed += size
    return downloaded
