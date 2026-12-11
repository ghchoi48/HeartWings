"""Update the authenticated binding and its adjacent slot file under the live lease."""

import hmac
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from maeumnarae.core import key_manager as km
from maeumnarae.core import live_database as live
from maeumnarae.core.database import Database, DatabaseError, DatabaseOpenError, SCHEMA_VERSION


def _context(info):
    return dict(db_id=info.db_id, generation=info.generation)


def _current(db, password):
    if db.is_locked or not db._process_lease or not db._slot_file:
        raise DatabaseOpenError('데이터를 다시 열어 주세요.')
    db._connect().close()
    data = km.read_key_file(db._slot_file)
    ctx = _context(km.inspect_key_file(data))
    if not hmac.compare_digest(km.unlock_password(data, password, **ctx), db._dek):
        raise km.AuthenticationError()
    return data, ctx


def resume_slot_update(path, credential, *, recovery=False):
    # The committed DB binding decides which authenticated document is authoritative.
    current, staged = live.slots_path(path), live.staged_slots_path(path)
    for source in (current, staged):
        if not source.is_file():
            continue
        try:
            db = live._open_pair(path, km.read_key_file(source), credential, recovery=recovery)
        except (km.KeyManagerError, DatabaseOpenError):
            continue
        with db.session() as con:
            live._integrity(con)
        if source == staged:
            live._move(staged, current, replace=True)
        else:
            staged.unlink()
            live._sync_dir(path.parent)
        return db
    raise km.AuthenticationError()


def _write_binding(db, old, new):
    with db.session(write=True) as con:
        result = con.execute(
            'UPDATE hw_key_binding SET db_id=?,generation=?,revision=?,recovery_slot=?,digest=? '
            'WHERE id=1 AND db_id=? AND generation=? AND revision=? AND recovery_slot IS ? AND digest=?',
            (*new, *old))
        if result.rowcount != 1:
            raise DatabaseError('보안 설정이 변경되었습니다. 다시 열어 주세요.')


def _publish(db, data, credential):
    current, staged = live.slots_path(db.path), live.staged_slots_path(db.path)
    old = db._binding
    info = km.inspect_key_file(data)
    new = live._binding(info)
    if new[:2] != old[:2] or new[2] != old[2] + 1:
        raise DatabaseError('보안 설정이 변경되었습니다. 다시 시도해 주세요.')
    live._safe(current)
    live._safe(staged)
    if os.path.lexists(staged):
        raise DatabaseError('보안 설정 변경을 마치려면 데이터를 다시 열어 주세요.')
    ctx = _context(info)
    if not hmac.compare_digest(km.unlock_password(data, credential, **ctx), db._dek):
        raise km.AuthenticationError()
    try:
        # Publish the restart candidate with the same write-through move as the live pair.
        with TemporaryDirectory(dir=db.path.parent, prefix='.slot-prepare-') as folder:
            prepared = Path(folder) / 'next'
            km.save_key_file(prepared, data, db._dek, **ctx)
            live._move(prepared, staged)
        _write_binding(db, old, new)
        try:
            live._move(staged, current, replace=True)
        except OSError:
            # A directory sync can fail after rename. Only roll back an unpublished file.
            if staged.exists():
                rollback = Database._from_dek(db._dek, db.path)
                rollback._binding = new
                _write_binding(rollback, new, old)
                staged.unlink()
                raise
            if km.read_key_file(current) != data:
                raise
            raise DatabaseError('저장 상태를 확인하려면 새 비밀번호로 다시 열어 주세요.') from None
        live._open_pair(db.path, km.read_key_file(current), credential).lock()
    except OSError:
        raise DatabaseError('보안 설정을 저장하지 못했습니다. 파일 권한을 확인해 주세요.') from None
    db._state.generation += 1
    db._generation = db._state.generation
    db._binding = new


def change_password(db, current, new):
    with db._session_lock:
        data, ctx = _current(db, current)
        if current == new:
            raise ValueError('새 비밀번호는 현재 비밀번호와 다르게 입력해 주세요.')
        _publish(db, km.change_slot(data, db._dek, 'password', new, **ctx), new)


def export_recovery(db, password):
    with db._session_lock:
        data, ctx = _current(db, password)
        return km.export_recovery_file(data, db._dek, **ctx)


def verify_recovery(db, code):
    with db._session_lock:
        db._connect().close()
        live._open_pair(db.path, km.read_key_file(db._slot_file), code, recovery=True).lock()


def prepare_recovery(db, password):
    with db._session_lock:
        data, ctx = _current(db, password)
        code = km.generate_recovery_key()
        candidate = km.change_slot(data, db._dek, 'recovery', code, **ctx)
        document = km.export_recovery_file(candidate, db._dek, **ctx)
        return candidate, document, code


def confirm_recovery(db, password, candidate, saved_file, code):
    with db._session_lock:
        _, ctx = _current(db, password)
        info = km.inspect_key_file(candidate)
        restored = km.open_recovery_file(saved_file, code, **ctx, slot_id=info.recovery_slot_id)
        if not hmac.compare_digest(restored, km.unlock_recovery(candidate, code, **ctx)):
            raise km.AuthenticationError()
        # Confirm the independently saved material against the actual current database.
        probe = Database._from_dek(restored, db.path)
        probe._binding = db._binding
        probe._connect().close()
        _publish(db, candidate, password)


def remove_recovery(db, password):
    with db._session_lock:
        data, ctx = _current(db, password)
        _publish(db, km.delete_slot(data, db._dek, 'recovery', **ctx), password)


def reset_password(path, code, new_password, recovery_file=None):
    path = Path(path).absolute()
    if recovery_file is None:
        db = live.open_live_database(code, path, recovery=True)
        try:
            with db._session_lock:
                data = km.read_key_file(db._slot_file)
                ctx = _context(km.inspect_key_file(data))
                candidate = km.change_slot(data, db._dek, 'password', new_password, **ctx)
                _publish(db, candidate, new_password)
        finally:
            db.lock()
        return

    identity, generation, slot = km.recovery_identity(recovery_file)
    dek = km.open_recovery_file(recovery_file, code, db_id=identity, generation=generation, slot_id=slot)
    db = Database._from_dek(dek, path)
    with db._session_lock:
        try:
            for item in (*reversed(path.parents), path, live.slots_path(path), live.staged_slots_path(path),
                         *(live._side(path, suffix) for suffix in ('-wal', '-journal', '-shm'))):
                live._safe(item)
            if not path.is_file() or live._pending(path).exists():
                raise DatabaseOpenError('데이터를 확인한 뒤 다시 시도해 주세요.')
            db._process_lease = live.process_lease(db)
            with db.session() as con:
                rows = con.execute('SELECT id,db_id,generation,revision,recovery_slot,digest FROM hw_key_binding').fetchmany(2)
                if len(rows) != 1 or con.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
                    raise km.AuthenticationError()
                row = tuple(rows[0])
                if (row[:3] != (1, identity, generation) or row[4] != slot or
                        type(row[3]) is not int or not 1 <= row[3] < km.MAX_COUNTER):
                    raise km.AuthenticationError()
                live._integrity(con)
            db._binding = row[1:]
            candidate = km.rebuild_from_recovery(recovery_file, code, new_password,
                db_id=identity, generation=generation, slot_id=slot, revision=row[3])
            staged = live.staged_slots_path(path)
            if staged.exists():
                data = km.read_key_file(staged)
                km.verify_key_file(data, dek, db_id=identity, generation=generation)
                binding = live._binding(km.inspect_key_file(data))
                if binding == db._binding:
                    live._move(staged, live.slots_path(path), replace=True)
                elif binding[2] == row[3] + 1:
                    # Preparation stopped before commit. The saved recovery file authenticated
                    # the current DB independently, including when its live file is missing.
                    staged.unlink()
                    live._sync_dir(path.parent)
                else:
                    raise DatabaseError(live._INVALID)
            _publish(db, candidate, new_password)
        finally:
            db.lock()
