"""Prepare a legacy conversion privately and publish only after recovery confirmation."""

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from maeumnarae.core import key_manager as km, live_database as live
from maeumnarae.core.database import DatabaseError


@dataclass
class Migration:
    folder: TemporaryDirectory
    manifest: str
    new_password: str = field(repr=False)

    @property
    def work(self):
        return Path(self.folder.name) / 'transaction'

    def close(self):
        self.new_password = ''
        self.folder.cleanup()


@contextmanager
def _access(db):
    with db._session_lock:
        if (db.is_locked or db.uses_keyslots or not db._process_lease or live.has_key_files(db.path)):
            raise DatabaseError('데이터 상태가 바뀌었습니다. 마음나래를 다시 열어 주세요.')
        if any(peer is not db and not peer.is_locked for peer in db._process_lease.clients):
            raise DatabaseError('다른 창에서 데이터를 사용하고 있습니다. 다른 창을 닫고 다시 시도하세요.')
        try:
            for part in (*reversed(db.path.parents), db.path,
                         *(live._side(db.path, suffix) for suffix in ('-wal', '-shm', '-journal'))):
                live._safe(part)
            yield
        except (OSError, db.driver.DatabaseError):
            raise DatabaseError('업데이트를 마치지 못했습니다. 저장 공간과 파일 권한을 확인해 주세요.') from None


def prepare(db, new_password, *, on_phase=None):
    with _access(db):
        km._password_bytes(new_password, new=True)
        if new_password == db._legacy_secret:
            raise ValueError('새 비밀번호는 기존 비밀번호와 다르게 입력해 주세요.')
        folder = TemporaryDirectory(dir=db.path.parent, prefix='.key-prepare-', ignore_cleanup_errors=True)
        try:
            work = Path(folder.name) / 'transaction'
            work.mkdir(mode=0o700)
            code = live._prepare(work, db, new_password, False, None, False, enroll=True, on_phase=on_phase)
            return Migration(folder, live._hash(work / 'manifest'), new_password), code
        except BaseException:
            folder.cleanup()
            raise


def apply(db, plan, code):
    with _access(db):
        work = plan.work
        for part in (work.parent, work, work / 'manifest', work / 'slots', work / 'previous.db',
                     work / 'next.db', work / 'phase'):
            live._safe(part)
        if live._hash(work / 'manifest') != plan.manifest:
            raise DatabaseError(live._INVALID)
        journal = json.loads((work / 'manifest').read_text(encoding='ascii'))
        data = km.read_key_file(work / 'slots')
        info = km.inspect_key_file(data)
        if (info.digest.hex() != journal['slots'] or live._hash(work / 'next.db') != journal['new']
                or live._hash(work / 'previous.db') != journal['old']):
            raise DatabaseError(live._INVALID)
        live._open_pair(work / 'next.db', data, code, recovery=True).lock()
        with live._exclusive(db):
            if live._hash(db.path) != journal['old']:
                raise DatabaseError('준비 중 데이터가 바뀌었습니다. 잠금 버튼을 누른 뒤 다시 열어 주세요.')
        # Keep both the path lock and the cross-process lease until publication finishes.
        lease = db._process_lease
        try:
            live._move(work, live._pending(db.path))
            result = live._resume(db, plan.new_password, allow_legacy=True)
        except BaseException:
            if os.path.lexists(live._pending(db.path)) or live.has_key_files(db.path):
                db._invalidate_sessions()
            raise
        db._invalidate_sessions()
        result._generation = result._state.generation
        result._process_lease = lease
        result._slot_file = live.slots_path(db.path)
        lease.clients.add(result)
        return result
