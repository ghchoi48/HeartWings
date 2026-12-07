"""명시적 대용량 검증: RUN_LARGE_BACKUP_TESTS=1 python -m unittest discover -s tests -p test_backup_files_large.py"""
import os
try:
    import resource
except ImportError:
    resource = None
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES
from maeumnarae.services.data_management.backup_files import prepare_download, prepare_restore, apply_restore


@unittest.skipUnless(os.environ.get('RUN_LARGE_BACKUP_TESTS') == '1' and resource is not None, '명시적으로 실행하는 512MB 경계·메모리 검증')
class LargeBackupTests(unittest.TestCase):
    def test_full_and_partial_near_limit_with_bounded_memory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = Database('large-source', root / 'source.db')
            source.initialize()
            with source.session(write=True) as connection:
                connection.execute("INSERT INTO transcripts(id,filename,roles,segments) VALUES (1,'합성 녹음','[]','[]')")
                connection.executemany('INSERT INTO transcript_audio VALUES (1,?,?)',
                                       ((part, b'x' * 1024 * 1024) for part in range(490)))
            part = 490
            while source.path.stat().st_size < MAX_BACKUP_BYTES - 4 * 1024 * 1024:
                with source.session(write=True) as connection:
                    connection.execute('INSERT INTO transcript_audio VALUES (1,?,?)', (part, b'x' * 1024 * 1024))
                part += 1
            source_size = source.path.stat().st_size
            self.assertGreater(source_size, 500 * 1024 * 1024)
            self.assertLessEqual(source_size, MAX_BACKUP_BYTES)
            base_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            for kind in ('full', 'counseling_school'):
                started = time.monotonic()
                target = Database('large-target', root / f'{kind}.db')
                target.initialize()
                workspace, path = prepare_download(source, kind=kind)
                try:
                    self.assertLessEqual(path.stat().st_size, MAX_BACKUP_BYTES)
                    prepared = prepare_restore(target, path, 'large-source', expected_kind=kind)
                    try:
                        self.assertEqual(prepared.summary['counts']['녹음 조각'], part)
                        apply_restore(target, prepared)
                    finally:
                        prepared.close()
                finally:
                    workspace.close()
                reopened = Database('large-source' if kind == 'full' else 'large-target', target.path)
                with reopened.session() as connection:
                    self.assertEqual(connection.execute('SELECT sum(length(content)) FROM transcript_audio').fetchone()[0], part * 1024 * 1024)
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                rss_delta_mb = (rss - base_rss) / (1024 * 1024 if sys.platform == 'darwin' else 1024)
                print(f'\n{kind}: source={source_size / 1024 / 1024:.1f} MiB, elapsed={time.monotonic() - started:.1f}s, RSS increase={rss_delta_mb:.1f} MiB', flush=True)
                self.assertLess(rss_delta_mb, 256)
            too_large = root / 'oversize.db'
            with too_large.open('wb') as stream:
                stream.truncate(MAX_BACKUP_BYTES + 1)
            with self.assertRaisesRegex(DatabaseError, '512MB'):
                prepare_restore(source, too_large, 'large-source')
