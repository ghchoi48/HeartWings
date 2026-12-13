"""Bounded ZIP_STORED container. Inspection never applies data to an operating DB."""

import hashlib
import hmac
import os
import stat
import struct
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_STORED, BadZipFile

from maeumnarae.core import backup_keys as keys, key_manager as km
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES, MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_io import CHUNK_BYTES, require_space, digest

NAMES = ('manifest.json', 'keyslots.json', 'payload.db')
# Fixed central headers and ASCII names only, without extra fields or comments.
DIRECTORY_BYTES = sum(46 + len(name) for name in NAMES)
INVALID = '백업 파일이 손상되었거나 지원하지 않는 형식입니다. 다른 백업 파일을 선택해 주세요.'


def _manifest(data):
    doc = km._object(data)
    fields = {'context', 'payload_size', 'payload_sha256', 'keyslots_sha256', 'mac'}
    hashes = ['payload_sha256', 'keyslots_sha256']
    if 'catalog_source_id' in doc:
        fields.add('catalog_source_id')
        hashes.append('catalog_source_id')
    km._fields(doc, fields)
    keys.check_context(doc['context'])
    if type(doc['payload_size']) is not int or not 0 < doc['payload_size'] <= MAX_BACKUP_BYTES:
        raise km.KeyFormatError()
    for name in hashes:
        value = doc[name]
        if type(value) is not str or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise km.KeyFormatError()
    km._binary(doc['mac'], 32)
    return doc


def write(path, payload, slots, ctx, dek, operation, *, catalog_source_id=None):
    size = payload.stat().st_size
    if not 0 < size <= MAX_BACKUP_BYTES:
        raise DatabaseError('백업 데이터가 지원 크기 512MB를 초과합니다.')
    require_space(path.parent, size + 256 * 1024)
    manifest = dict(context=ctx, payload_size=size, payload_sha256=digest(payload, operation),
                    keyslots_sha256=hashlib.sha256(slots).hexdigest())
    if catalog_source_id is not None:
        manifest['catalog_source_id'] = catalog_source_id
    manifest['mac'] = keys.mac(manifest, dek, ctx, b'hw/backup/manifest/v1')
    with path.open('xb') as output:
        os.chmod(path, 0o600)
        with ZipFile(output, 'w', compression=ZIP_STORED, allowZip64=False) as archive:
            for name, data in (('manifest.json', km._json(manifest)), ('keyslots.json', slots), ('payload.db', None)):
                info = ZipInfo(name)
                info.external_attr = (stat.S_IFREG | 0o600) << 16
                info.compress_type = ZIP_STORED
                with archive.open(info, 'w') as member:
                    if data is not None:
                        member.write(data)
                    else:
                        with payload.open('rb') as source:
                            count = 0
                            while chunk := source.read(CHUNK_BYTES):
                                operation.check()
                                count += len(chunk)
                                if count > size:
                                    raise DatabaseError(INVALID)
                                member.write(chunk)
                            if count != size:
                                raise DatabaseError(INVALID)
        output.flush()
        os.fsync(output.fileno())
    if path.stat().st_size > MAX_CONTAINER_BYTES:
        raise DatabaseError(INVALID)


def _layout(stream):
    """Bound the central directory before ZipFile allocates its entry list."""
    size = stream.seek(0, 2)
    if not 22 < size <= MAX_CONTAINER_BYTES:
        raise DatabaseError(INVALID)
    stream.seek(-22, 2)
    signature, disk, start_disk, entries_disk, entries, cd_size, cd_offset, comment = struct.unpack('<4s4H2IH', stream.read(22))
    if (signature != b'PK\x05\x06' or disk or start_disk or entries_disk != 3 or entries != 3 or
            comment or cd_size != DIRECTORY_BYTES or cd_offset + cd_size != size - 22):
        raise DatabaseError(INVALID)
    # ZipFile can follow a ZIP64 locator on read even with allowZip64=False.
    # Its location would overlap the final mandatory directory entry.
    stream.seek(-42, 2)
    if stream.read(4) == b'PK\x06\x07':
        raise DatabaseError(INVALID)
    stream.seek(0)
    archive = ZipFile(stream, 'r', allowZip64=False)
    try:
        infos = archive.infolist()
        if tuple(i.orig_filename for i in infos) != NAMES:
            raise DatabaseError(INVALID)
        offset = 0
        for info in infos:
            limit = MAX_BACKUP_BYTES if info.filename == 'payload.db' else km.MAX_FILE_BYTES
            if (info.header_offset != offset or info.compress_type != ZIP_STORED or info.flag_bits or
                    info.extra or info.comment or info.volume or info.extract_version > 20 or
                    info.compress_size != info.file_size or not 0 < info.file_size <= limit or
                    stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)):
                raise DatabaseError(INVALID)
            stream.seek(offset)
            header = stream.read(30)
            if len(header) != 30:
                raise DatabaseError(INVALID)
            sig, version, flags, compression, time, date, crc, compressed, raw, namesize, extrasize = struct.unpack('<4s5H3I2H', header)
            if (sig != b'PK\x03\x04' or version != info.extract_version or flags or compression or extrasize or
                    namesize != len(info.filename) or crc != info.CRC or compressed != info.file_size or raw != info.file_size or
                    stream.read(namesize) != info.filename.encode('ascii')):
                raise DatabaseError(INVALID)
            offset += 30 + namesize + info.file_size
        if offset != cd_offset:
            raise DatabaseError(INVALID)
        return archive
    except BaseException:
        archive.close()
        raise


def catalog_hint(path):
    """Read bounded display metadata only. Authentication still requires inspect()."""
    try:
        with Path(path).open('rb') as stream, _layout(stream) as archive:
            manifest = _manifest(archive.read('manifest.json'))
            if archive.getinfo('payload.db').file_size != manifest['payload_size']:
                return {}
            return manifest
    except (DatabaseError, BadZipFile, ValueError, OSError, EOFError, struct.error, NotImplementedError):
        return {}


def credential_hint(path):
    """Unverified UI hint only. Always authenticate the selected file in inspect."""
    try:
        with Path(path).open('rb') as stream, _layout(stream) as archive:
            return tuple(slot['type'] for slot in keys.parse(archive.read('keyslots.json'))['slots'])
    except (DatabaseError, BadZipFile, ValueError, OSError, EOFError, struct.error):
        return ()


def inspect(path, destination, credential, operation, *, recovery=False):
    """Authenticate and extract encrypted payload to a caller-owned NEW temporary path.

    This is a creation verifier, not a restore/schema-trust decision for arbitrary inputs.
    The caller owns the returned temporary Database and must lock it when finished.
    """
    database = None
    created = False
    try:
        with Path(path).open('rb') as stream, _layout(stream) as archive:
            manifest = _manifest(archive.read('manifest.json'))
            slots = archive.read('keyslots.json')
            parsed = keys.parse(slots)
            if (parsed['context'] != manifest['context'] or
                    hashlib.sha256(slots).hexdigest() != manifest['keyslots_sha256'] or
                    archive.getinfo('payload.db').file_size != manifest['payload_size']):
                raise DatabaseError(INVALID)
            ctx, dek = keys.unlock(slots, credential, recovery=recovery)
            unsigned = {k: v for k, v in manifest.items() if k != 'mac'}
            if not hmac.compare_digest(manifest['mac'], keys.mac(unsigned, dek, ctx, b'hw/backup/manifest/v1')):
                raise DatabaseError(INVALID)
            require_space(destination.parent, manifest['payload_size'])
            hasher = hashlib.sha256()
            with destination.open('xb') as output:
                created = True
                os.chmod(destination, 0o600)
                with archive.open('payload.db') as source:
                    count = 0
                    while chunk := source.read(CHUNK_BYTES):
                        operation.check()
                        count += len(chunk)
                        if count > manifest['payload_size']:
                            raise DatabaseError(INVALID)
                        hasher.update(chunk)
                        output.write(chunk)
                if count != manifest['payload_size'] or hasher.hexdigest() != manifest['payload_sha256']:
                    raise DatabaseError(INVALID)
                output.flush()
                os.fsync(output.fileno())
        database = Database._from_dek(dek, destination)
        database._read_only = True
        with database.session() as connection:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('PRAGMA trusted_schema=OFF')
            connection.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
            if connection.execute('PRAGMA user_version').fetchone()[0] != (ctx['schema_version'] if ctx['kind'] == 'full' else 0):
                raise DatabaseError(INVALID)
            objects = {tuple(row) for row in connection.execute(
                "SELECT type,name FROM sqlite_master WHERE name='hw_backup_metadata'")}
            if objects != {('table', 'hw_backup_metadata')}:
                raise DatabaseError(INVALID)
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='view' OR "
                                  "(type='table' AND sql NOT LIKE 'CREATE TABLE %') LIMIT 1").fetchone():
                raise DatabaseError(INVALID)
            if connection.execute('SELECT 1 FROM hw_backup_metadata WHERE length(CAST(metadata AS BLOB))>? LIMIT 1',
                                  (km.MAX_FILE_BYTES,)).fetchone():
                raise DatabaseError(INVALID)
            rows = connection.execute('SELECT id,metadata FROM hw_backup_metadata').fetchmany(2)
            if [tuple(r) for r in rows] != [(1, keys.internal_metadata(ctx, slots))]:
                raise DatabaseError(INVALID)
            if (list(connection.execute('PRAGMA cipher_integrity_check')) or
                    [r[0] for r in connection.execute('PRAGMA integrity_check')] != ['ok'] or
                    connection.execute('PRAGMA foreign_key_check').fetchone()):
                raise DatabaseError(INVALID)
        return ctx, database
    except BaseException as error:
        if database:
            database.lock()
        if created:
            destination.unlink(missing_ok=True)
        operation.check()
        if isinstance(error, km.AuthenticationError):
            raise DatabaseError('백업 비밀번호 또는 복구 키가 올바르지 않습니다. 입력한 내용을 확인해 주세요.') from None
        if isinstance(error, (km.KeyManagerError, BadZipFile, ValueError, OSError)):
            raise DatabaseError(INVALID) from None
        raise
