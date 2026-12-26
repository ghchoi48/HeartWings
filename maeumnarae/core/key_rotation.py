"""Rotate a live SQLCipher pair under the Phase 02 publication journal."""

import hashlib
import hmac
import json
import os
import shutil
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from maeumnarae.core import key_manager as km, live_database as live
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.google_api_schema import GOOGLE_API_SCHEMA, GOOGLE_API_TABLES
from maeumnarae.core.slot_management import _current, _write_binding


@dataclass
class Rotation:
    workspace: TemporaryDirectory
    original: str
    previous_hash: str
    binding: tuple
    slots: bytes

    def close(self):
        self.workspace.cleanup()


@contextmanager
def _access(db, password):
    with db._session_lock:
        try:
            path = db.path
            for part in (*reversed(path.parents), path, live.slots_path(path),
                         *(live._side(path, s) for s in ('-wal', '-shm', '-journal'))):
                live._safe(part)
            if any(os.path.lexists(p) for p in (live._pending(path), live.staged_slots_path(path))):
                raise DatabaseError('보안 설정 변경을 마치려면 데이터를 다시 열어 주세요.')
            data, ctx = _current(db, password)
            if any(other is not db and not other.is_locked for other in db._process_lease.clients):
                raise DatabaseError('다른 창에서 데이터를 사용하고 있습니다. 닫은 뒤 다시 시도해 주세요.')
            yield data, ctx
        except (OSError, db.driver.DatabaseError):
            raise DatabaseError('암호화 키 교체를 완료하지 못했습니다. 저장 공간과 파일 권한을 확인해 주세요.') from None


def _preserve_previous(db, source, previous, original):
    # 연결 해제 뒤에도 삭제된 페이지가 남을 수 있다. 운영 표를 쓴 적이 있으면
    # 이전 키로 열 수 있는 새 파일에 검증한 일반 자료와 빈 운영 표만 보존한다.
    used = any(row[0] in GOOGLE_API_TABLES for row in source.execute('SELECT name FROM sqlite_sequence'))
    if not used and not source.execute('SELECT 1 FROM google_api_accounts LIMIT 1').fetchone():
        shutil.copyfile(db.path, previous)
        if live._hash(previous) != original:
            raise DatabaseError(live._INVALID)
        return
    from maeumnarae.services.data_management.backup_io import BackupOperation
    from maeumnarae.services.data_management.independent_backup import copy_full_data

    archive = Database._from_dek(db._dek, previous, create=True)
    try:
        with archive.session(write=True) as out:
            copy_full_data(source, out, previous, BackupOperation(), size_limit=None)
            for statement in GOOGLE_API_SCHEMA:
                out.execute(statement)
            out.execute(live._BIND_SQL)
            out.execute('INSERT INTO hw_key_binding VALUES(1,?,?,?,?,?)', db._binding)
    finally:
        archive.lock()


def prepare_rotation(db, current, new):
    """Keep only ciphertext while the user saves the new recovery key."""
    with _access(db, current) as (old, ctx):
        if current == new:
            raise ValueError('새 비밀번호는 현재 비밀번호와 다르게 입력해 주세요.')
        with live._exclusive(db) as source:
            live._integrity(source)
            if shutil.disk_usage(db.path.parent).free < 2 * db.path.stat().st_size + 32 * 1024**2:
                raise DatabaseError('저장 공간이 부족합니다. 공간을 확보한 후 다시 시도해 주세요.')
            folder = TemporaryDirectory(dir=db.path.parent, prefix='.key-prepare-', ignore_cleanup_errors=True)
            try:
                work = Path(folder.name) / 'transaction'
                work.mkdir(mode=0o700)
                previous = work / 'previous.db'
                original = live._hash(db.path)
                _preserve_previous(db, source, previous, original)
                live._sync(previous)
                previous_hash = live._hash(previous)
                km.save_key_file(live.slots_path(previous), old, db._dek, **ctx)
                backup = live._open_pair(previous, km.read_key_file(live.slots_path(previous)), current)
                try:
                    with backup.session() as con:
                        live._integrity(con)
                finally:
                    backup.lock()
                live._record(work, 'backup')
                ctx['generation'] += 1
                code = km.generate_recovery_key()
                data, key = km.create_key_file(new, recovery_key=code, **ctx)
                if hmac.compare_digest(key, db._dek):
                    raise DatabaseError(live._INVALID)
                return Rotation(folder, original, previous_hash, db._binding, data), code
            except BaseException:
                folder.cleanup()
                raise


def confirm_rotation(db, current, new, plan, code):
    with _access(db, current) as (old, ctx):
        if db._binding != plan.binding or current == new:
            raise DatabaseError(live._INVALID)
        ctx['generation'] += 1
        info = km.inspect_key_file(plan.slots)
        key = km.unlock_password(plan.slots, new, **ctx)
        restored = km.unlock_recovery(plan.slots, code, **ctx)
        if not hmac.compare_digest(key, restored) or hmac.compare_digest(key, db._dek):
            raise km.AuthenticationError()
        work = Path(plan.workspace.name) / 'transaction'
        target = work / 'next.db'
        for part in (work.parent, work, work / 'previous.db', live.slots_path(work / 'previous.db')):
            live._safe(part)
        if any(os.path.lexists(item) for item in (target, work / 'manifest', work / 'slots',
                *(live._side(target, suffix) for suffix in ('-wal', '-shm', '-journal')))):
            raise DatabaseError('교체 준비를 취소하고 처음부터 다시 시도해 주세요.')
        with live._exclusive(db) as source:
            if live._hash(db.path) != plan.original:
                raise DatabaseError('준비 중 데이터가 변경되었습니다. 취소한 뒤 처음부터 다시 시도해 주세요.')
            if (live._hash(work / 'previous.db') != plan.previous_hash
                    or km.read_key_file(live.slots_path(work / 'previous.db')) != old):
                raise DatabaseError(live._INVALID)
            candidate = Database._from_dek(key, target, create=True)
            try:
                with closing(candidate._connect()) as dest:
                    source.backup(dest, pages=256)
                    live._same_contents(source, dest)
                _write_binding(candidate, db._binding, live._binding(info))
                km.save_key_file(work / 'slots', plan.slots, key, **ctx)
                probe = live._bound_database(target, restored, info)
                try:
                    with probe.session() as con:
                        live._integrity(con)
                finally:
                    probe.lock()
            finally:
                candidate.lock()
            live._sync(target)
            manifest = work / 'manifest'
            manifest.write_text(json.dumps(dict(operation_id=str(uuid4()), old=plan.original,
                previous_hash=plan.previous_hash, previous_slots=hashlib.sha256(old).hexdigest(), new=live._hash(target),
                slots=info.digest.hex())), encoding='ascii')
            live._sync(manifest)
            live._record(work, 'prepared')
        # Hold the OS lease through retirement, even after invalidating the last session.
        lease = db._process_lease
        try:
            live._move(work, live._pending(db.path))
        finally:
            if live._pending(db.path).exists():
                db._invalidate_sessions()
        live._resume(db, new).lock()


def resume_rotation(path, credential, recovery, journal, data, previous_slots, identifier):
    """Complete either interrupted rename using the verified new credential."""
    work = live._pending(path)
    previous = work / 'previous.db'
    old_slots = live.slots_path(previous)
    live._safe(old_slots)
    old = km.read_key_file(old_slots)
    before, after = map(km.inspect_key_file, (old, data))
    if (before.digest.hex() != previous_slots or live._hash(previous) != journal.get('previous_hash', journal['old'])
            or before.db_id != after.db_id or after.generation != before.generation + 1
            or after.revision != 1 or not after.recovery_slot_id):
        raise DatabaseError(live._INVALID)
    slots = live.slots_path(path)
    staged = work / 'next.db'
    candidate = staged if staged.exists() else path
    if (live._hash(candidate) != journal['new'] or km.read_key_file(slots) not in (old, data)
            or (candidate == staged and live._hash(path) != journal['old'])):
        raise DatabaseError(live._INVALID)
    for item in (candidate, path):
        if any(os.path.lexists(live._side(item, s)) for s in ('-wal', '-shm', '-journal')):
            raise DatabaseError(live._INVALID)
    probe = live._open_pair(candidate, data, credential, recovery=recovery)
    try:
        with probe.session() as con:
            live._integrity(con)
    finally:
        probe.lock()
    if (work / 'slots').exists():
        live._move(work / 'slots', slots, replace=True)
    live._record(work, 'slots-published')
    if candidate == staged:
        live._move(staged, path, replace=True)
    live._record(work, 'database-published')
    db = live._open_pair(path, km.read_key_file(slots), credential, recovery=recovery)
    try:
        with db.session() as con:
            live._integrity(con)
        live._record(work, 'verified')
        live._move(work, live._side(path, '.before-rotation-' + identifier))
        return db
    except BaseException:
        db.lock()
        raise
