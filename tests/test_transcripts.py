from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.models import CounselingInput, StudentInput
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.transcript_repo import Transcript, TranscriptRepository, plain_text
from maeumnarae.repositories.shared._support import utc_text
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.data_management.partial_backup import create_partial_backup, restore_partial_backup
from maeumnarae.services.data_management.database_maintenance import create_backup, restore_backup


class TranscriptTests(unittest.TestCase):
    def test_delete_transcript_removes_audio_and_preserves_counseling(self):
        self.draft.audio = b'recorded audio'
        entry = self.logs.create(self.value, transcripts=[self.draft])
        key = self.repo.list(entry.id)[0][0]
        other = self.repo.save(None, None, Transcript('other.wav', {}, []))
        deletion = DeletionRepository(self.db)
        deletion.delete('transcript', key)
        with self.db.session() as connection:
            self.assertEqual(connection.execute(
                'SELECT count(*) FROM transcript_audio WHERE transcript_id=?', (key,)).fetchone()[0], 0)
            self.assertIsNotNone(connection.execute(
                'SELECT id FROM counseling WHERE id=?', (entry.id,)).fetchone())
        self.assertEqual([row['id'] for row in self.repo.overview()], [other])
        with self.assertRaises(NotFoundError):
            deletion.delete('transcript', key)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.db'
        self.db = Database('demo-only', self.path)
        self.db.initialize()
        student = StudentRepository(self.db).create(StudentInput(name='모의 학생', grade=1, classroom='1'))
        self.value = CounselingInput(student_id=student.id, starts_at=datetime.now(timezone.utc), title='모의 상담')
        self.repo = TranscriptRepository(self.db)
        self.logs = CounselingRepository(self.db)
        self.draft = Transcript('상담.m4a', {'1': '상담교사'}, [
            dict(start=3.4, end=5.1, speaker='1', text='안녕하세요?', overlap=False)])

    def test_audio_roundtrip_and_stale_edit(self):
        self.draft.title = '상담 축어록 제목'
        self.draft.audio = b'01' * (11 * 1024 * 1024)
        entry = self.logs.create(self.value, transcripts=[self.draft])
        key = self.repo.list(entry.id)[0][0]
        for full in (False, True):
            if full:
                saved = create_backup(self.db)
                restore_backup(self.db, saved, 'demo-only')
            else:
                saved = create_partial_backup(self.db, 'counseling_school')
                self.logs.delete(entry.id)
                restore_partial_backup(self.db, saved, 'demo-only', 'counseling_school')
            self.db = Database('demo-only', self.path)
            self.logs = CounselingRepository(self.db)
            self.repo = TranscriptRepository(self.db)
            self.assertEqual(self.repo.load(entry.id, key).audio, self.draft.audio)
            self.assertEqual(self.repo.load(entry.id, key).title, self.draft.title)
            self.assertEqual(self.repo.overview()[0]['title'], self.draft.title)
        draft = self.repo.load(entry.id, key)
        self.assertEqual(plain_text(draft), '[00:00:03] 상담교사: 안녕하세요?')
        draft.audio = b''
        self.repo.save(entry.id, utc_text(entry.created_at), draft)
        with self.assertRaises(ConflictError):
            self.repo.save(entry.id, utc_text(entry.created_at), draft)
        self.assertEqual(self.repo.load(entry.id, key).audio, self.draft.audio)
        self.logs.delete(entry.id)
        self.assertEqual(self.repo.list(entry.id), [])
        with self.assertRaises(NotFoundError):
            self.repo.save(entry.id, utc_text(entry.created_at), self.draft)

    def test_atomic_create_and_v5_upgrade(self):
        with self.assertRaises(AttributeError):
            self.logs.create(self.value, transcripts=[self.draft, None])
        self.assertFalse(self.logs.list())
        with self.db.session(write=True) as connection:
            connection.execute('DROP TABLE transcript_audio')
            connection.execute('DROP TABLE transcripts')
            connection.execute('PRAGMA user_version=5')
        self.db.initialize()
        entry = self.logs.create(self.value, transcripts=[self.draft])
        self.assertEqual(self.repo.destinations()[0]['id'], entry.id)
        self.assertEqual(self.repo.list(entry.id)[0][1], '상담.m4a')

    def test_v6_title_migration(self):
        entry = self.logs.create(self.value, transcripts=[self.draft])
        with self.db.session(write=True) as connection:
            connection.execute('ALTER TABLE transcripts DROP COLUMN title')
            connection.execute('PRAGMA user_version=6')
        self.db.initialize()
        key = self.repo.list(entry.id)[0][0]
        self.assertEqual(self.repo.load(entry.id, key).title, self.draft.filename)

    def test_independent_transcript_link_change_and_unlink(self):
        key = self.repo.save(None, None, self.draft)
        draft = self.repo.load(None, key)
        self.assertIsNone(self.repo.overview()[0]['counseling_id'])
        first = self.logs.create(self.value)
        second = self.logs.create(self.value)
        for entry in (first, second):
            self.repo.save(entry.id, utc_text(entry.created_at), draft)
            draft = self.repo.load(entry.id, key)
            self.assertEqual(self.repo.overview()[0]['counseling_id'], entry.id)
        self.repo.save(None, None, draft)
        draft = self.repo.load(None, key)
        self.repo.save(second.id, utc_text(second.created_at), draft)
        self.logs.delete(second.id)
        self.assertEqual(self.repo.load(None, key).filename, self.draft.filename)
        saved = create_partial_backup(self.db, 'counseling_school')
        restore_partial_backup(self.db, saved, 'demo-only', 'counseling_school')
        self.db = Database('demo-only', self.path)
        self.assertEqual(TranscriptRepository(self.db).load(None, key).filename, self.draft.filename)

