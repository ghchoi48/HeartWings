import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import stat

from maeumnarae.core import backup_keys as keys, key_manager as km
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import backup_container as container
from maeumnarae.services.data_management import backup_catalog as catalog
from maeumnarae.services.data_management.backup_io import BackupOperation


class ContainerTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.password = 'independent synthetic backup password'
        self.code = km.generate_recovery_key()
        self.ctx = keys.context('full', str(uuid4()))
        self.slots, self.dek = keys.create(self.ctx, self.password, self.code)
        self.payload = self.root / 'payload.db'
        db = Database._from_dek(self.dek, self.payload, create=True)
        with db.session(write=True) as con:
            con.execute(f'PRAGMA user_version={self.ctx["schema_version"]}')
            con.execute('CREATE TABLE hw_backup_metadata(id INTEGER PRIMARY KEY, metadata TEXT)')
            con.execute('INSERT INTO hw_backup_metadata VALUES(1,?)', (keys.internal_metadata(self.ctx, self.slots),))
            con.execute('CREATE TABLE sample(value TEXT)')
            con.execute('INSERT INTO sample VALUES(?)', ('synthetic private student',))
        db.lock()
        self.path = self.root / 'backup.mnbak'
        container.write(self.path, self.payload, self.slots, self.ctx, self.dek, BackupOperation())

    def test_password_recovery_and_no_plaintext_metadata(self):
        self.assertEqual(container.credential_hint(self.path), ('password', 'recovery'))
        self.assertEqual(container.credential_hint(self.payload), ())
        for index, (credential, recovery) in enumerate(((self.password, False), (self.code, True))):
            ctx, db = container.inspect(self.path, self.root / f'opened{index}.db', credential, BackupOperation(), recovery=recovery)
            try:
                self.assertEqual(ctx, self.ctx)
                self.assertEqual(db._dek, self.dek)
                with db.session() as con:
                    self.assertEqual(con.execute('SELECT value FROM sample').fetchone()[0], 'synthetic private student')
            finally:
                db.lock()
        with ZipFile(self.path) as z:
            for name in ('manifest.json', 'keyslots.json'):
                self.assertNotIn(b'synthetic private student', z.read(name))
                self.assertNotIn(self.password.encode(), z.read(name))
                self.assertNotIn(self.code.encode(), z.read(name))

    def test_keys_are_independent_and_live_documents_rejected(self):
        second, other = keys.create(self.ctx, self.password)
        self.assertNotEqual(other, self.dek)
        self.assertNotEqual(keys.parse(second)['slots'][0]['salt'], keys.parse(self.slots)['slots'][0]['salt'])
        live, _ = km.create_key_file(self.password)
        with self.assertRaises(km.KeyFormatError):
            keys.unlock(live, self.password)
        with self.assertRaises(km.AuthenticationError):
            keys.unlock(second, self.code, recovery=True)

    def test_cost_context_and_slot_tampering_rejected(self):
        for mutation in ('cost', 'kind', 'nonce', 'mac'):
            doc = json.loads(self.slots)
            if mutation == 'cost':
                doc['slots'][0]['params']['memory_kib'] *= 1024
            elif mutation == 'kind':
                doc['context']['kind'] = 'personal'
                doc['context']['payload_version'] = 3
            elif mutation == 'nonce':
                doc['slots'][0]['nonce'] = km._encode(bytes(12))
            else:
                doc['mac'] = km._encode(bytes(32))
            if mutation == 'cost':
                with patch.object(km, '_kek', side_effect=AssertionError('KDF reached')):
                    with self.assertRaises(km.KeyFormatError):
                        keys.unlock(km._json(doc), self.password)
            else:
                with self.assertRaises(km.AuthenticationError):
                    keys.unlock(km._json(doc), self.password)

    def test_container_corruption_and_wrong_password_preserve_input(self):
        original = self.path.read_bytes()
        for index, data in enumerate((original + b'junk', original[:-1], b'PK' + bytes(60))):
            path = self.root / f'bad{index}.mnbak'
            path.write_bytes(data)
            with self.assertRaises(DatabaseError):
                container.inspect(path, self.root / 'no.db', self.password, BackupOperation())
            self.assertEqual(path.read_bytes(), data)
            self.assertFalse((self.root / 'no.db').exists())
        with self.assertRaises(DatabaseError):
            container.inspect(self.path, self.root / 'no.db', 'wrong', BackupOperation())
        self.assertEqual(self.path.read_bytes(), original)

    def test_legacy_catalog_and_authenticated_catalog_scope(self):
        stat = self.path.stat()
        info = catalog.build_backup_metadata(
            self.path, created_at=self.ctx['created_at'], kind='full', reason='manual',
            source_id='a' * 64, size=stat.st_size, mtime_ns=stat.st_mtime_ns,
            app_version=self.ctx['app_version'], schema_version=self.ctx['schema_version'])
        catalog.write_json(self.path.with_suffix('.mnbak.json'), info)
        self.assertEqual(catalog._catalog_entry(self.path, stat), info)

        forged = self.root / 'forged.mnbak'
        with ZipFile(self.path) as source, ZipFile(forged, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name == 'manifest.json':
                    data = km._json(dict(json.loads(data), catalog_source_id='b' * 64))
                target.writestr(name, data)
        self.assertEqual(container.catalog_hint(forged)['catalog_source_id'], 'b' * 64)
        with self.assertRaises(DatabaseError):
            container.inspect(forged, self.root / 'no.db', self.password, BackupOperation())

    def test_manifest_and_payload_tamper(self):
        with ZipFile(self.path) as z:
            entries = {name: z.read(name) for name in z.namelist()}
        for changed in ('manifest.json', 'payload.db', 'keyslots.json'):
            values = dict(entries)
            if changed == 'manifest.json':
                doc = json.loads(values[changed])
                doc['payload_sha256'] = '0' * 64
                values[changed] = km._json(doc)
            else:
                values[changed] = values[changed][:-1] + bytes([values[changed][-1] ^ 1])
            path = self.root / f'{changed}.mnbak'
            with ZipFile(path, 'w') as z:
                for name, data in values.items():
                    z.writestr(name, data)
            with self.assertRaises(DatabaseError):
                container.inspect(path, self.root / 'rejected.db', self.password, BackupOperation())
            self.assertFalse((self.root / 'rejected.db').exists())

    def test_strict_members_and_compression_are_rejected_before_kdf(self):
        with ZipFile(self.path) as z:
            entries = [(i.filename, z.read(i)) for i in z.infolist()]
        for kind in ('duplicate', 'path', 'absolute', 'compressed', 'extra', 'link', 'comment'):
            path = self.root / f'{kind}.mnbak'
            with ZipFile(path, 'w') as z:
                for index, (name, data) in enumerate(entries):
                    info = ZipInfo('../payload.db' if kind == 'path' and index == 2 else name)
                    if kind == 'absolute' and index == 2:
                        info.filename = '/payload.db'
                    if kind == 'duplicate' and index == 2:
                        info.filename = 'manifest.json'
                    if kind == 'extra':
                        info.extra = b'\xfe\xca\x00\x00'
                    if kind == 'link':
                        info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    if kind == 'compressed':
                        info.compress_type = ZIP_DEFLATED
                    z.writestr(info, data)
                if kind == 'comment':
                    z.comment = b'not allowed'
            with patch.object(keys, '_kek', side_effect=AssertionError('KDF reached')):
                with self.assertRaises(DatabaseError):
                    container.inspect(path, self.root / 'rejected.db', self.password, BackupOperation())
            self.assertFalse((self.root / 'rejected.db').exists())

    def test_directory_and_real_size_limits_before_processing(self):
        original = self.path.read_bytes()
        invalid = self.root / 'invalid.mnbak'
        with patch.object(container, 'ZipFile', side_effect=AssertionError('ZIP reader reached')):
            for data in (original[:-42] + b'PK\x06\x07' + original[-38:],
                         original[:-22] + b'x' + original[-22:-10] +
                         (container.DIRECTORY_BYTES + 1).to_bytes(4, 'little') + original[-6:]):
                invalid.write_bytes(data)
                with self.assertRaises(DatabaseError):
                    container.inspect(invalid, self.root / 'no.db', self.password, BackupOperation())
            with invalid.open('wb') as stream:
                stream.truncate(container.MAX_CONTAINER_BYTES + 1)
            with self.assertRaises(DatabaseError):
                container.inspect(invalid, self.root / 'no.db', self.password, BackupOperation())
        with self.payload.open('r+b') as stream:
            stream.truncate(512 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(DatabaseError, '512MB'):
            container.write(self.root / 'over.mnbak', self.payload, self.slots, self.ctx, self.dek, BackupOperation())
        self.assertFalse((self.root / 'over.mnbak').exists())
        self.assertFalse((self.root / 'no.db').exists())

    def test_internal_binding_is_checked_even_with_valid_outer_mac(self):
        db = Database._from_dek(self.dek, self.payload)
        with db.session(write=True) as con:
            con.execute("UPDATE hw_backup_metadata SET metadata='{}'")
        db.lock()
        path = self.root / 'mismatch.mnbak'
        container.write(path, self.payload, self.slots, self.ctx, self.dek, BackupOperation())
        with self.assertRaises(DatabaseError):
            container.inspect(path, self.root / 'mismatch.db', self.password, BackupOperation())
        self.assertFalse((self.root / 'mismatch.db').exists())

    def test_size_boundary_and_malformed_context(self):
        size = self.payload.stat().st_size
        with patch.object(container, 'MAX_BACKUP_BYTES', size):
            path = self.root / 'boundary.mnbak'
            container.write(path, self.payload, self.slots, self.ctx, self.dek, BackupOperation())
            _, db = container.inspect(path, self.root / 'boundary.db', self.password, BackupOperation())
            db.lock()
        with patch.object(container, 'MAX_BACKUP_BYTES', size - 1):
            with self.assertRaises(DatabaseError):
                container.write(self.root / 'over.mnbak', self.payload, self.slots, self.ctx, self.dek, BackupOperation())
        doc = json.loads(self.slots)
        doc['context']['kind'] = []
        with self.assertRaises(km.KeyFormatError):
            keys.unlock(km._json(doc), self.password)

    def test_foreign_members_invalid_json_and_algorithms(self):
        other = keys.context('full', str(uuid4()))
        slots, dek = keys.create(other, self.password)
        second = self.root / 'second.mnbak'
        container.write(second, self.payload, slots, other, dek, BackupOperation())
        with ZipFile(self.path) as z, ZipFile(second) as other_zip:
            entries = {name: z.read(name) for name in z.namelist()}
            doc = json.loads(self.slots)
            doc['slots'][0]['kdf'] = 'unsupported'
            cases = [('keyslots.json', km._json(doc)), ('manifest.json', b'{'),
                     ('keyslots.json', other_zip.read('keyslots.json')),
                     ('manifest.json', other_zip.read('manifest.json'))]
        for name, value in cases:
            path = self.root / 'swap.mnbak'
            with ZipFile(path, 'w') as z:
                for member, data in entries.items():
                    z.writestr(member, value if member == name else data)
            with patch.object(keys, '_kek', side_effect=AssertionError('KDF reached')), self.assertRaises(DatabaseError):
                container.inspect(path, self.root / 'no.db', self.password, BackupOperation())
            self.assertFalse((self.root / 'no.db').exists())
