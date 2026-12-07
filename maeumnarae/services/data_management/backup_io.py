"""백업 전용 파일 작업·취소·임시 작업 공간. 일반 문서 업로드와 분리한다."""

import hashlib
import os
import shutil
from pathlib import Path
from threading import Event, Lock
from uuid import uuid4

from maeumnarae.core.database import DatabaseError

CHUNK_BYTES = 1024 * 1024
SPACE_MARGIN = 32 * CHUNK_BYTES


class BackupCancelled(DatabaseError):
    pass


class BackupOperation:
    def __init__(self):
        self.event = Event()
        self.lock = Lock()
        self.phase = '준비 중'
        self.cancelable = True

    def cancel(self):
        with self.lock:
            if self.cancelable:
                self.event.set()

    def check(self):
        if self.event.is_set():
            raise BackupCancelled('작업을 취소했습니다. 현재 DB는 변경하지 않았습니다.')

    def step(self, phase, *, cancelable=True):
        with self.lock:
            self.check()
            self.phase, self.cancelable = phase, cancelable


def require_space(folder: Path, required: int):
    if shutil.disk_usage(folder).free < required + SPACE_MARGIN:
        raise DatabaseError('백업 작업에 필요한 저장 공간이 부족합니다. 여유 공간을 확보해 주세요.')


def digest(path: Path, operation=None) -> str:
    result = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(CHUNK_BYTES):
            if operation:
                operation.check()
            result.update(chunk)
    return result.hexdigest()


def copy_file(source: Path, destination: Path, *, limit: int, operation=None):
    size = source.stat().st_size
    if not 0 < size <= limit:
        raise DatabaseError(f'비어 있지 않은 {limit // CHUNK_BYTES}MB 이하의 백업 파일을 선택해 주세요.')
    require_space(destination.parent, size)
    with source.open('rb') as incoming, destination.open('xb') as outgoing:
        os.chmod(destination, 0o600)
        count = 0
        while chunk := incoming.read(CHUNK_BYTES):
            if operation:
                operation.check()
            count += len(chunk)
            if count > limit:
                raise DatabaseError('백업 파일이 지원 크기를 초과합니다.')
            outgoing.write(chunk)
        if count != size:
            raise DatabaseError('복사 중 백업 파일이 변경되었습니다. 다시 선택해 주세요.')
        outgoing.flush()
        os.fsync(outgoing.fileno())


def _lease(stream):
    if os.name == 'nt':
        import msvcrt
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def clean_abandoned_workspaces(root: Path):
    """프로세스가 종료되어 임대 잠금이 풀린 앱 작업 폴더만 정리한다."""
    if not root.exists():
        return
    for path in root.glob('backup-work-*'):
        if path.is_symlink() or not path.is_dir():
            continue
        # 새 작업은 잠금을 잡은 뒤 준비 표시를 남긴다. 구버전은 .lease 자체를 잠갔다.
        marker = path / ('.lock' if (path / '.ready').is_file() else '.lease')
        if marker.is_symlink() or not marker.is_file():
            continue
        try:
            with marker.open('r+b') as stream:
                _lease(stream)
            shutil.rmtree(path)
        except OSError:
            continue


class BackupWorkspace:
    def __init__(self, database, *, root=None):
        root = root if root is not None else database.path.parent / 'backups' / '.work'
        if root.is_symlink():
            raise DatabaseError('백업 임시 폴더는 심볼릭 링크를 사용할 수 없습니다.')
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        clean_abandoned_workspaces(root)
        self.path = root / f'backup-work-{uuid4().hex}'
        self.path.mkdir(mode=0o700)
        self.stream = None
        try:
            self.stream = (self.path / '.lock').open('x+b')
            self.stream.write(b'1')
            self.stream.flush()
            _lease(self.stream)
            (self.path / '.ready').touch(exist_ok=False)
        except BaseException:
            if self.stream:
                self.stream.close()
            shutil.rmtree(self.path, ignore_errors=True)
            raise

    def __enter__(self):
        return self.path

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.stream.close()
        shutil.rmtree(self.path, ignore_errors=True)
