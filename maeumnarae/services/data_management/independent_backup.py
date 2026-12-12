"""Independent manual, scheduled and pre-restore backups."""

import hashlib
import hmac
import os
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from maeumnarae.core import backup_keys as keys, key_manager as km, live_database as live
from maeumnarae.core.database import Database, DatabaseError, SCHEMA, GOOGLE_CALENDAR_SCHEMA, SCHEMA_VERSION
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES
from maeumnarae.services.data_management import partial_backup as partial, backup_container as container
from maeumnarae.services.data_management.partial_backup_files import create_partial_file, read_rows
from maeumnarae.services.data_management.backup_names import available_path, backup_filename
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupWorkspace, require_space

# Phase 05 must validate restore before a product build can expose this feature.
RELEASED = False
APP_VERSION_SQL = 'CREATE TABLE app_db_version (id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL)'
METADATA_SQL = 'CREATE TABLE hw_backup_metadata (id INTEGER PRIMARY KEY CHECK(id=1), metadata TEXT NOT NULL)'


def manual_enabled(database):
    return RELEASED or database.uses_keyslots


def authenticate_current(database, password):
    with database._session_lock:
        if database.is_locked:
            raise DatabaseError('현재 마음나래를 다시 연 뒤 백업해 주세요.')
        if database.uses_keyslots:
            from maeumnarae.core.slot_management import _current
            _current(database, password)
        else:
            if not hmac.compare_digest(km._password_bytes(password), database._legacy_secret.encode('utf-8')):
                raise km.AuthenticationError()
            database._connect().close()


def _rows_digest(connection, table, columns, operation):
    digest = hashlib.sha256()
    names = ','.join(f'"{name}"' for name in columns)
    for row in connection.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid'):
        operation.check()
        for value in row:
            data = value if isinstance(value, bytes) else repr(value).encode('utf-8')
            digest.update(type(value).__name__.encode('ascii') + b':' + str(len(data)).encode('ascii') + b':')
            digest.update(data)
    return digest.digest()


def _full(database, path, dek, metadata, operation):
    target = Database._from_dek(dek, path, create=True)
    try:
        with database.session() as source, target.session(write=True) as out:
            os.chmod(path, 0o600)
            source.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
            out.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
            tables = partial._check_schema(source)
            for statement in (*SCHEMA, GOOGLE_CALENDAR_SCHEMA):
                if not statement.lstrip().startswith('CREATE TRIGGER'):
                    out.execute(statement)
            for table, statement in partial.OPTIONAL_SCHEMAS.items():
                if table in tables:
                    out.execute(statement)
            columns = dict(partial.COLUMNS)
            if source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_db_version'").fetchone():
                out.execute(APP_VERSION_SQL)
                tables.add('app_db_version')
                columns['app_db_version'] = ('id', 'version')
            out.execute('PRAGMA defer_foreign_keys=ON')
            # Fresh app-owned schema: never copy operating binding, keys, or deleted pages.
            for table in [*partial.ORDER, 'app_db_version']:
                if table not in tables:
                    continue
                operation.step('백업 데이터를 복사하고 있습니다.')
                names = ','.join(f'"{name}"' for name in columns[table])
                placeholders = ','.join('?' for _ in columns[table])
                for row in source.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid'):
                    operation.check()
                    out.execute(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', tuple(row))
                    if path.stat().st_size > MAX_BACKUP_BYTES:
                        raise DatabaseError('전체 백업이 지원 크기 512MB를 초과합니다.')
                if _rows_digest(source, table, columns[table], operation) != _rows_digest(out, table, columns[table], operation):
                    raise DatabaseError('백업 데이터 확인에 실패했습니다. 다시 백업해 주세요.')
            out.execute('DELETE FROM sqlite_sequence')
            for row in source.execute('SELECT name,seq FROM sqlite_sequence'):
                if row[0] not in tables:
                    raise DatabaseError('지원하지 않는 DB 구조입니다.')
                out.execute('INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)', tuple(row))
            out.execute(METADATA_SQL)
            out.execute('INSERT INTO hw_backup_metadata VALUES(1,?)', (metadata,))
            # Author snapshot triggers must not rewrite historical authors during copying.
            for statement in SCHEMA:
                if statement.lstrip().startswith('CREATE TRIGGER'):
                    out.execute(statement)
            out.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            if out.execute('PRAGMA foreign_key_check').fetchone():
                raise DatabaseError('백업 데이터 연결 관계를 확인하지 못했습니다.')
    finally:
        target.lock()


def verified_automatic(database, name):
    # A display sidecar cannot authorize deletion of a container.
    from maeumnarae.services.data_management.backup_catalog import backup_path
    if name.endswith('.db'):
        if database.uses_keyslots:
            return False
        try:
            Database.open_backup(database._legacy_secret, backup_path(database, name)).lock()
            return True
        except DatabaseError:
            return False
    with BackupWorkspace(database) as workspace:
        try:
            ctx, probe = container.inspect(backup_path(database, name), workspace / 'verify.db',
                                           managed_credential(database), BackupOperation())
        except DatabaseError:
            return False
        probe.lock()
        return ctx.get('reason') == 'automatic'


def managed_credential(database):
    if database.is_locked:
        raise DatabaseError('DB를 다시 열어 주세요.')
    if database.uses_keyslots:
        try:
            if database._slot_file:
                return keys.BackupRoot(km.read_key_file(database._slot_file), database._dek, database._binding)
        except (km.KeyManagerError, OSError):
            pass
        raise DatabaseError('백업 보호 정보를 확인할 수 없습니다. 운영 복구 키와 보안 설정을 확인해 주세요.')
    if live.has_key_files(database.path) or not database._legacy_secret:
        raise DatabaseError('백업 보호 정보를 확인할 수 없습니다.')
    return database._legacy_secret


def create(database, destination, password, *, managed_reason=None, kind='full', recovery_key=None,
           reuse_current=False, operation=None, when=None):
    """Create a new .mnbak without overwriting a file.

    A None destination selects the standard local backup name.
    recovery_key must be a newly generated, user-confirmed backup-only key.
    No credential is retained after this synchronous operation returns.
    """
    operation = operation or BackupOperation()
    try:
        with database._session_lock:
            operation.check()
            if database.is_locked:
                raise DatabaseError('현재 마음나래를 다시 연 뒤 백업해 주세요.')
            when = when or datetime.now().astimezone()
            if destination is None:
                name = backup_filename(managed_reason or 'manual', kind, when)
                destination = available_path(database.path.parent / 'backups', name)
            destination = Path(destination).absolute()
            if destination.suffix.lower() != '.mnbak':
                raise DatabaseError('백업 파일 이름은 .mnbak로 끝나야 합니다.')
            for path in (*reversed(destination.parents), destination):
                live._safe(path)
            if destination.exists():
                raise DatabaseError('같은 이름의 파일이 있습니다. 다른 이름으로 저장해 주세요.')
            if reuse_current:
                authenticate_current(database, password)
            if managed_reason is not None:
                password = managed_credential(database)
            ctx = keys.context(kind, database._binding[0] if database._binding else str(uuid4()), managed_reason, when=when)
            slots, dek = keys.create(ctx, password, recovery_key)
            metadata = keys.internal_metadata(ctx, slots)
            # Use the destination volume so final publication is atomic.
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            size = database.path.stat().st_size
            wal = Path(str(database.path) + '-wal')
            if wal.exists():
                size += wal.stat().st_size
            require_space(destination.parent, size * 3 + 256 * 1024)
            live._safe(destination.parent / '.work')
            with BackupWorkspace(database, root=destination.parent / '.work') as workspace:
                payload, packaged = workspace / 'payload.db', workspace / 'candidate.mnbak'
                operation.step('백업 파일을 만들고 있습니다.')
                if kind == 'full':
                    _full(database, payload, dek, metadata, operation)
                else:
                    create_partial_file(database, kind, payload, operation, backup_dek=dek, metadata=metadata)
                operation.step('백업 파일을 확인하고 있습니다.')
                container.write(packaged, payload, slots, ctx, dek, operation)
                for index, (credential, recovery) in enumerate([(password, False)] + ([(recovery_key, True)] if recovery_key else [])):
                    verified_ctx, probe = container.inspect(packaged, workspace / f'check{index}.db', credential, operation, recovery=recovery)
                    try:
                        if verified_ctx != ctx:
                            raise DatabaseError(container.INVALID)
                        if kind != 'full':
                            with probe.session() as con:
                                rows, _ = read_rows(con, kind, operation, authenticated_metadata=metadata)
                                for values in rows.values():
                                    if values is not None:
                                        for _ in values:
                                            operation.check()
                    finally:
                        probe.lock()
                    probe.path.unlink()
                # The complete encrypted container has been fsynced and independently opened.
                operation.step('백업 파일을 최종 저장하는 동안에는 취소할 수 없습니다. 잠시 기다려 주세요.', cancelable=False)
                live._move(packaged, destination)
            if (destination.parent == database.path.absolute().parent / 'backups'
                    and not os.path.lexists(destination.with_suffix('.mnbak.json'))):
                from maeumnarae.services.data_management.backup_catalog import database_id, write_json
                try:
                    stat = destination.stat()
                    reason = managed_reason or 'manual'
                    write_json(destination.with_suffix('.mnbak.json'), dict(
                        id=destination.stem, created_at=ctx['created_at'], kind=kind, reason=reason,
                        source_id=database_id(database), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                        app_version=ctx['app_version'], schema_version=ctx['schema_version'], verification='verified'))
                except OSError:
                    if managed_reason:
                        raise
                    pass  # The verified file remains available as an unclassified backup.
            return destination
    except Exception as error:
        operation.check()
        if isinstance(error, km.AuthenticationError):
            raise DatabaseError('현재 비밀번호가 올바르지 않습니다. 다시 입력해 주세요.') from None
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, km.KeyManagerError):
            raise DatabaseError(str(error)) from None
        raise DatabaseError('백업 파일을 저장하지 못했습니다. 저장 공간과 폴더 권한을 확인한 뒤 다시 시도해 주세요.') from None
