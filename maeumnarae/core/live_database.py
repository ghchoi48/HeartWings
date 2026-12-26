"""운영 파일만 사용하는 생성·마이그레이션·게시 경계. 백업 입력은 여기로 보내지 않는다."""

import ctypes
import hashlib
import json
import os
import shutil
import stat
import tempfile
import weakref
from contextlib import closing, contextmanager
from itertools import zip_longest
from pathlib import Path
from uuid import UUID, uuid4

from maeumnarae.core import key_manager as km
from maeumnarae.core.database import Database, DatabaseError, DatabaseOpenError, SCHEMA_VERSION, read_schema_version


BINDING = "hw_key_binding"
_BIND_SQL = """CREATE TABLE hw_key_binding (
    id INTEGER PRIMARY KEY CHECK(id=1), db_id TEXT NOT NULL, generation INTEGER NOT NULL,
    revision INTEGER NOT NULL, recovery_slot TEXT, digest BLOB NOT NULL)"""
_INVALID = "보안 설정과 데이터가 일치하지 않습니다. 기존 파일을 보존하고 복구 자료를 확인해 주세요."


def _side(path, suffix):
    return path.with_name(path.name + suffix)


def slots_path(path):
    return _side(path, ".keyslots.json")


def staged_slots_path(path):
    return _side(path, ".keyslots.next")


def reset_slots_path(path):
    return _side(path, ".keyslots.reset")


def _pending(path):
    return _side(path, ".key-update")


def _archive(path):
    return _side(path, ".before-keyslots")


def _safe(path):
    # lstat includes dangling links and Windows junctions.
    try:
        s = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise DatabaseError(_INVALID)


def is_new_target(path):
    candidates = (path, slots_path(path), staged_slots_path(path), _pending(path), _archive(path),
                  *(_side(path, s) for s in ("-wal", "-shm", "-journal")))
    if any(os.path.lexists(p) for p in candidates):
        return False
    # A surviving rotation archive also indicates a missing live pair.
    prefix = os.path.normcase(path.name + ".before-rotation-")
    try:
        with os.scandir(path.parent) as entries:
            return not any(os.path.normcase(entry.name).startswith(prefix) for entry in entries)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def has_key_files(path):
    return any(os.path.lexists(p) for p in (slots_path(path), staged_slots_path(path), _pending(path), _archive(path),
                                             reset_slots_path(path)))


def rotation_pending(path):
    return slots_path(_pending(path) / "previous.db").is_file()


def migration_pending(path):
    return (_pending(path) / "previous.db").is_file() and not rotation_pending(path)


def needs_previous_password(path):
    return migration_pending(path) and not (_pending(path) / "displaced.db").exists()


def offers_password_reset(path):
    if _pending(path).exists():
        return rotation_pending(path)
    for source in (slots_path(path), staged_slots_path(path), reset_slots_path(path)):
        try:
            _safe(source)
            if source.is_file() and km.inspect_key_file(km.read_key_file(source)).recovery_slot_id is not None:
                return True
        except (DatabaseError, km.KeyManagerError, OSError):
            continue
    return False


class _Lease:
    """One OS lease shared by this process's live clients until the last handle releases it."""

    def __init__(self, path):
        self.clients = weakref.WeakSet()
        filename = _side(path, ".key-lock")
        _safe(filename)
        stream = filename.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise DatabaseError("다른 프로그램에서 데이터를 사용하고 있습니다. 닫은 뒤 다시 시도해 주세요.") from None
        self._close = weakref.finalize(self, stream.close)


def process_lease(database):
    """Caller holds the path's session lock and keeps the result until access ends."""
    ref = getattr(database._state, "process_lease", None)
    lease = ref() if ref else None
    if lease is None:
        lease = _Lease(database.path)
        database._state.process_lease = weakref.ref(lease)
    return lease


def _sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _move(src, dst, *, replace=False):
    if os.name == "nt":
        from ctypes import wintypes
        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
        move.restype = wintypes.BOOL
        if not move(str(src), str(dst), 8 | int(replace)):  # MOVEFILE_WRITE_THROUGH
            raise ctypes.WinError(ctypes.get_last_error())
    elif replace:
        os.replace(src, dst)
    elif src.is_dir():
        if os.path.lexists(dst):
            raise FileExistsError()
        os.rename(src, dst)
    else:
        os.link(src, dst)
        src.unlink()
    _sync_dir(dst.parent)
    if src.parent != dst.parent:
        _sync_dir(src.parent)


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _sync(path):
    with path.open("r+b") as stream:
        os.fsync(stream.fileno())


def _record(folder, phase):
    with tempfile.NamedTemporaryFile(dir=folder, prefix="phase-", delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(phase.encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
    _move(tmp, folder / "phase", replace=True)


def _integrity(connection):
    if (list(connection.execute("PRAGMA cipher_integrity_check"))
            or [r[0] for r in connection.execute("PRAGMA integrity_check")] != ["ok"]
            or connection.execute("PRAGMA foreign_key_check").fetchone()):
        raise DatabaseError("데이터 이상 여부 확인에 실패했습니다. 기존 파일을 확인해 주세요.")


def _legacy_schema(connection):
    names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if not 1 <= version <= SCHEMA_VERSION or BINDING in names or not {
            "students", "teachers", "counseling", "school_settings"} <= names:
        raise DatabaseError(_INVALID)


@contextmanager
def _exclusive(db):
    if not db.path.is_file() or not db.path.stat().st_size:
        raise DatabaseError(_INVALID)
    db._existing_only = True
    with closing(db._connect()) as con:
        con.execute("PRAGMA busy_timeout=0")
        # Reject active readers/writers before taking the byte-stable rollback-mode copy.
        if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise DatabaseError("데이터가 사용 중입니다. 다른 창을 닫아 주세요.")
        if con.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
            raise DatabaseError("데이터 파일 잠금을 확보하지 못했습니다.")
        con.execute("PRAGMA locking_mode=EXCLUSIVE")
        con.execute("BEGIN EXCLUSIVE")
        con.commit()  # EXCLUSIVE locking_mode keeps the lock until close.
        yield con


def _same_contents(source, target):
    schema = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    if list(map(tuple, source.execute(schema))) != list(map(tuple, target.execute(schema))):
        raise DatabaseError("복사한 데이터 구조가 다릅니다.")
    for pragma in ("user_version", "application_id"):
        sql = "PRAGMA " + pragma
        if source.execute(sql).fetchone()[0] != target.execute(sql).fetchone()[0]:
            raise DatabaseError("복사한 데이터 버전이 다릅니다.")
    for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        name = '"' + row[0].replace('"', '""') + '"'
        # Online page backup preserves the table b-tree, including rowids and sqlite_sequence.
        query = f"SELECT * FROM {name} NOT INDEXED"
        for left, right in zip_longest(source.execute(query), target.execute(query)):
            if left is None or right is None or tuple(left) != tuple(right):
                raise DatabaseError("복사한 레코드 수 또는 내용이 다릅니다.")


def _binding(info):
    return (info.db_id, info.generation, info.revision, info.recovery_slot_id, info.digest)


def _bound_database(path, dek, info, *, live_slots=None):
    db = Database._from_dek(dek, path)
    db._binding = _binding(info)
    if live_slots is None:
        # 백업 및 키 교체 중인 후보 파일은 검증만 하고 변경하지 않는다.
        with closing(db._connect()) as con:
            read_schema_version(con)
        return db
    db._slot_file = live_slots
    with closing(db._connect(allow_upgrade=True)) as con:
        _integrity(con)
        version = read_schema_version(con)
    if version < SCHEMA_VERSION:
        db.initialize()
        db._connect().close()
    return db


def _open_pair(path, data, password, *, recovery=False, live_slots=None):
    info = km.inspect_key_file(data)
    unlock = km.unlock_recovery if recovery else km.unlock_password
    dek = unlock(data, password, db_id=info.db_id, generation=info.generation)
    return _bound_database(path, dek, info, live_slots=live_slots)


def issue_recovery_material(password):
    code = km.generate_recovery_key()
    data, _ = km.create_key_file(password, recovery_key=code)
    return data, code


def _prepare(work, live, password, create, school, onboarding, recovery_material=None, seed=None,
             *, enroll=False, on_phase=None):
    source_path = live.path
    old_hash = None
    size = 0 if create else source_path.stat().st_size
    wal = _side(source_path, "-wal")
    if wal.exists():
        size += wal.stat().st_size
    if shutil.disk_usage(work).free < 2 * size + 32 * 1024**2:
        raise DatabaseError("업데이트에 필요한 저장 공간이 부족합니다.")
    if not create:
        with _exclusive(live) as source:
            _legacy_schema(source)
            _integrity(source)
            old = work / "previous.db"
            shutil.copyfile(source_path, old)
            _sync(old)
            old_hash = _hash(old)
            if old_hash != _hash(source_path):
                raise DatabaseError(_INVALID)
        _record(work, "backup")
        if on_phase:
            on_phase("convert")

    if recovery_material is None:
        data, dek = km.create_key_file(password)
    else:
        data, confirmed_code = recovery_material
        info = km.inspect_key_file(data)
        dek = km.unlock_password(data, password, db_id=info.db_id, generation=info.generation)
    info = km.inspect_key_file(data)
    next_path = work / "next.db"
    candidate = Database._from_dek(dek, next_path, create=True)
    if create and seed is not None:
        # Only the normalized, application-built staging DB may seed a new pair.
        with closing(seed._connect()) as source, closing(candidate._connect()) as target:
            source.backup(target, pages=256)
            _same_contents(source, target)
            _integrity(target)
    elif create:
        candidate.initialize(school, onboarding=onboarding)
    else:
        previous = Database(live._legacy_secret, old)
        previous._existing_only = True
        with closing(previous._connect()) as source, closing(candidate._connect()) as target:
            _integrity(source)
            source.backup(target, pages=256)
            if on_phase:
                on_phase("verify")
            _same_contents(source, target)
            _integrity(target)
        # Apply supported application schema upgrades only to the verified candidate.
        candidate.initialize()
        if enroll:
            ctx = dict(db_id=info.db_id, generation=info.generation)
            code = km.generate_recovery_key()
            data = km.change_slot(data, dek, 'recovery', code, **ctx)
            info = km.inspect_key_file(data)
    with candidate.session(write=True) as con:
        con.execute(_BIND_SQL)
        con.execute("INSERT INTO hw_key_binding VALUES (1,?,?,?,?,?)", _binding(info))
    if recovery_material is not None:
        restored = km.unlock_recovery(data, confirmed_code, db_id=info.db_id, generation=info.generation)
        _bound_database(next_path, restored, info).lock()
    km.save_key_file(work / "slots", data, dek, db_id=info.db_id, generation=info.generation)
    reopened = _open_pair(next_path, data, password)
    with reopened.session() as con:
        _integrity(con)
    reopened.lock()
    candidate.lock()
    _sync(next_path)
    manifest = work / "manifest"
    manifest.write_text(json.dumps({"operation_id": str(uuid4()), "old": old_hash, "new": _hash(next_path),
                                    "slots": hashlib.sha256(data).hexdigest()}), encoding="ascii")
    _sync(manifest)
    _record(work, "prepared")
    if enroll and not create:
        return code


def _resume(live, password, *, allow_legacy=False, recovery=False):
    path = live.path
    work = _pending(path)
    slots = slots_path(path)
    for name in ("previous.db", "displaced.db", "next.db", "slots", "manifest", "phase"):
        _safe(work / name)
    with (work / "manifest").open("rb") as stream:
        payload = stream.read(1025)
    if len(payload) > 1024:
        raise DatabaseError(_INVALID)
    journal = json.loads(payload)
    if type(journal) is not dict:
        raise DatabaseError(_INVALID)
    identifier = None
    if "operation_id" in journal:
        identifier = journal.pop("operation_id")
        if not isinstance(identifier, str) or str(UUID(identifier, version=4)) != identifier:
            raise DatabaseError(_INVALID)
    rotation = "previous_slots" in journal
    if rotation:
        if identifier is None:
            raise DatabaseError(_INVALID)
        previous_slots = journal.pop("previous_slots")
    elif recovery:
        raise DatabaseError("보안 설정을 마치려면 비밀번호를 입력해 주세요.")
    expected = {"old", "new", "slots"}
    if rotation and "previous_hash" in journal:
        expected.add("previous_hash")
    if journal.keys() != expected:
        raise DatabaseError(_INVALID)
    with (work / "phase").open("rb") as stream:
        phase = stream.read(32)
    if phase not in (b"prepared", b"original-preserved", b"slots-published", b"database-published", b"verified"):
        raise DatabaseError(_INVALID)
    for key in expected:
        if key == "old" and journal[key] is None:
            continue
        if type(journal[key]) is not str or len(journal[key]) != 64 or any(
                c not in "0123456789abcdef" for c in journal[key]):
            raise DatabaseError(_INVALID)
    next_path = work / "next.db"
    staged_slots = work / "slots"
    data = km.read_key_file(staged_slots if staged_slots.exists() else slots)
    if hashlib.sha256(data).hexdigest() != journal["slots"]:
        raise DatabaseError(_INVALID)
    old_hash = journal["old"]
    if rotation:
        from maeumnarae.core.key_rotation import resume_rotation
        return resume_rotation(path, password, recovery, journal, data, previous_slots, identifier)
    if old_hash is not None and not allow_legacy:
        raise DatabaseError("기존 데이터의 보안 업데이트는 아직 지원하지 않습니다.")
    # The original was opened and verified before displacement. After an interruption
    # past that point, verify both retained copies by hash and authenticate the new pair.
    if old_hash is not None and _hash(work / "previous.db") != old_hash:
        raise DatabaseError(_INVALID)
    staged = next_path.is_file()
    candidate = next_path if staged else path
    if not candidate.is_file() or _hash(candidate) != journal["new"]:
        raise DatabaseError(_INVALID)
    _open_pair(candidate, data, password).lock()
    if slots.exists() and km.read_key_file(slots) != data:
        raise DatabaseError(_INVALID)
    displaced = work / "displaced.db"
    if old_hash is not None and not displaced.exists():
        if not staged:
            raise DatabaseError(_INVALID)
        with _exclusive(live) as con:
            _legacy_schema(con)
            if _hash(path) != old_hash:
                raise DatabaseError("준비 이후 기존 데이터가 변경되었습니다. 원본을 보존했습니다.")
            if os.name != "nt":
                _move(path, displaced)
        if os.name == "nt":
            # SQLite on Windows does not share DELETE access. Any competing open blocks the move.
            _move(path, displaced)
        _record(work, "original-preserved")
    if displaced.exists():
        if old_hash is None or _hash(displaced) != old_hash:
            raise DatabaseError(_INVALID)
        if path.exists() and os.path.samefile(path, displaced):
            # POSIX interruption between link and unlink.
            path.unlink()
            _sync_dir(path.parent)
    if staged and old_hash is None and path.exists() and not os.path.samefile(path, next_path):
        raise DatabaseError(_INVALID)
    for suffix in ("-wal", "-shm", "-journal"):
        if _side(path, suffix).exists():
            raise DatabaseError("사용 중인 데이터 파일이 있습니다. 다른 프로그램을 닫아 주세요.")
    if not slots.exists():
        _move(staged_slots, slots)
    _record(work, "slots-published")
    if staged:
        if path.exists() and os.path.samefile(path, next_path):
            next_path.unlink()  # interrupted POSIX no-clobber link
        else:
            _move(next_path, path)
    _record(work, "database-published")
    db = _open_pair(path, data, password)
    with db.session() as con:
        _integrity(con)
    _record(work, "verified")
    # Atomically retire the journal, retaining the verified original and hashes.
    _move(work, _archive(path))
    return db


def open_live_database(password, path, *, create=False, school=None, onboarding=False,
                       recovery_material=None, legacy=False, initialize=None, _restore_seed=None,
                       previous_password=None):
    """Application sessions always require the database password."""
    return _open_live_database(password, path, create=create, school=school, onboarding=onboarding,
                               recovery_material=recovery_material, legacy=legacy, initialize=initialize,
                               _restore_seed=_restore_seed, previous_password=previous_password)


def _open_live_database(password, path, *, create=False, school=None, onboarding=False,
                        recovery_material=None, recovery=False, legacy=False, initialize=None, _restore_seed=None,
                        previous_password=None):
    """Create an explicit new pair, resume its publication, or authenticate an existing pair."""
    path = Path(path).absolute()
    live = Database(password, path)
    with live._session_lock:
        try:
            for part in (*reversed(path.parents), path, slots_path(path), staged_slots_path(path), _pending(path), _archive(path),
                         *(_side(path, s) for s in ("-wal", "-shm", "-journal"))):
                _safe(part)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lease = process_lease(live)
            # A reset commits when the live DB is unlinked. Until then its slots are recoverable.
            reset_slots = reset_slots_path(path)
            _safe(reset_slots)
            if reset_slots.exists():
                if (not reset_slots.is_file() or slots_path(path).exists() or staged_slots_path(path).exists()
                        or _pending(path).exists()):
                    raise DatabaseError(_INVALID)
                if path.is_file():
                    _move(reset_slots, slots_path(path), replace=True)
                elif create and is_new_target(path):
                    km.inspect_key_file(km.read_key_file(reset_slots))
                    reset_slots.unlink()
                    _sync_dir(path.parent)
            if legacy and not has_key_files(path):
                if create != is_new_target(path) or recovery:
                    raise DatabaseError(_INVALID)
                if not create:
                    if not path.is_file() or not path.stat().st_size:
                        raise DatabaseError(_INVALID)
                    live._existing_only = True
                    with live.session() as con:
                        _legacy_schema(con)
                # Initialize under the lease before exposing a new path to other clients.
                if initialize:
                    initialize(live, school, onboarding=onboarding)
                else:
                    live.initialize(school, onboarding=onboarding)
                live._existing_only = True
                db = live
            elif _pending(path).exists():
                if create:
                    raise DatabaseError("보안 설정을 마치려면 다시 열고 비밀번호를 입력해 주세요.")
                if previous_password is not None and needs_previous_password(path):
                    live._legacy_secret = previous_password
                db = _resume(live, password, allow_legacy=True, recovery=recovery)
            elif create != is_new_target(path):
                raise DatabaseError("데이터 파일 상태가 변경되었습니다. 다시 열어 주세요.")
            elif staged_slots_path(path).exists():
                from maeumnarae.core.slot_management import resume_slot_update
                db = resume_slot_update(path, password, recovery=recovery)
            elif slots_path(path).exists():
                slots = slots_path(path)
                db = _open_pair(path, km.read_key_file(slots), password, recovery=recovery, live_slots=slots)
            else:
                if not create or recovery or _archive(path).exists():
                    raise DatabaseError(_INVALID)
                # Private preparation never changes the live pair. Only a fully verified directory
                # can become the fixed, restart-visible publication journal.
                with tempfile.TemporaryDirectory(prefix=".key-prepare-", dir=path.parent,
                                                 ignore_cleanup_errors=True) as workspace:
                    work = Path(workspace) / "transaction"
                    work.mkdir(mode=0o700)
                    _prepare(work, live, password, create, school, onboarding, recovery_material, _restore_seed)
                    _move(work, _pending(path))
                db = _resume(live, password)
            db._process_lease = lease
            lease.clients.add(db)
            if db.uses_keyslots:
                db._slot_file = slots_path(path)
                if initialize:
                    initialize(db)
            return db
        except (km.KeyManagerError, DatabaseError):
            raise
        except (OSError, live.driver.DatabaseError, ValueError, TypeError):
            raise DatabaseOpenError("보안 업데이트를 완료하지 못했습니다. 파일 권한과 다른 창의 사용 여부를 확인해 주세요.") from None
