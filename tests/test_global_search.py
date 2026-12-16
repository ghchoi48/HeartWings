from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize
from unittest import TestCase

from maeumnarae.core.database import Database, DatabaseOpenError
from maeumnarae.core.models import (CalendarEventInput, CalendarInput, CounselingCaseInput, CounselingInput,
                                    GroupAttendanceInput, GroupCounselingInput, GroupLogInput, StudentInput)
from maeumnarae.core.search_index import INDEX_TABLES
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.group_counseling_repo import GroupCounselingRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.data_management import partial_backup
from maeumnarae.services.data_management.backup_files import apply_restore, create_local_backup, prepare_restore


class GlobalSearchTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'test.db'
        self.db = Database('test password', self.path)
        self.addCleanup(self.db.lock)
        self.db.initialize()
        self.search = SearchRepository(self.db)
        self.students = StudentRepository(self.db)
        self.student = self.students.create(StudentInput(name='김가람', grade=1, classroom='2', nickname='봄'))
        case = CaseRepository(self.db).save(CounselingCaseInput(student_id=self.student.id, title='학교 적응'))
        self.logs = CounselingRepository(self.db)
        self.value = CounselingInput(student_id=self.student.id, case_id=case.id, title='교우관계 돌아보기',
                                     starts_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
                                     content_format='html', content_markdown='<p>친구와 <b>대</b>화 &amp; 연습</p>',
                                     private_note_html='<p>비밀단어</p>')
        self.log = self.logs.create(self.value)

    def test_existing_records_short_mixed_and_normalized_korean(self):
        for query in ('봄', '가람', '김가람', normalize('NFD', '김가람')):
            with self.subTest(query=query):
                self.assertEqual(self.search.search(query)[0].source, 'students')
        hit, = self.search.search('김가람 대화', {'individual'})
        self.assertEqual((hit.record_id, hit.owner_id, hit.excerpt), (self.log.id, self.student.id, '친구와 대화 & 연습'))
        self.assertEqual(self.search.search('비밀단어'), [])
        self.assertEqual(self.search.search('김가람', []), [])
        self.assertEqual(self.search.search('   '), [])

    def test_advanced_filters(self):
        for query in ('교우관계', '관계'):
            self.assertEqual(self.search.search(query, field='title')[0].record_id, self.log.id)
            self.assertEqual(self.search.search(query, field='body'), [])
        self.assertEqual(len(self.search.search('김가람', field='detail')), 2)
        self.assertEqual(len(self.search.search('친구와 대화', field='body', phrase=True)), 1)
        self.assertEqual(len(self.search.search('친구와 연습', field='body')), 1)
        self.assertEqual(self.search.search('친구와 연습', phrase=True), [])
        self.assertEqual(self.search.search('김가람', ['individual'], exclude='학교 연습'), [])
        self.assertEqual(len(self.search.search('김가람', exclude='% _')), 3)
        with self.assertRaises(ValueError):
            self.search.search('김가람', field='unknown')

    def test_literal_queries_and_title_weight(self):
        self.logs.create(self.value.model_copy(update=dict(title='다른 회기', content_markdown='교우관계 10%_ "OR"')))
        for term in ('교우관계', '관계'):
            self.assertEqual(self.search.search(term, {'individual'})[0].record_id, self.log.id)
        for literal in ('%', '_', '%_', '"OR"', '10%'):
            with self.subTest(literal=literal):
                self.assertEqual([r.title for r in self.search.search(literal)], ['다른 회기'])
        self.assertEqual(self.search.search('*'), [])
        self.assertEqual(self.search.search('교우관계', limit=1, offset=1)[0].title, '다른 회기')

    def test_sync_across_connections_rollback_rebuild_and_lock(self):
        self.assertEqual(self.search.rebuild(), 3)
        other = Database('test password', self.path)
        self.addCleanup(other.lock)
        with other.session(write=True) as con:
            con.execute("UPDATE students SET name='이여름' WHERE id=?", (self.student.id,))
        self.assertEqual(self.search.search('김가람'), [])
        self.assertEqual(len(self.search.search('이여름')), 3)
        with self.assertRaises(RuntimeError), other.session(write=True) as con:
            con.execute("UPDATE counseling SET title='롤백예시'")
            raise RuntimeError
        self.assertEqual(self.search.search('롤백예시'), [])
        with other.session(write=True) as con:
            con.execute('DELETE FROM counseling WHERE id=?', (self.log.id,))
        self.assertEqual(self.search.search('교우관계'), [])
        self.assertEqual(self.search.rebuild(), 2)
        self.assertEqual(len(self.search.search('이여름')), 2)
        self.db.lock()
        with self.assertRaises(DatabaseOpenError):
            self.search.search('이여름')

    def test_transcript_text_and_edits(self):
        self.search.rebuild()
        with self.db.session(write=True) as con:
            con.execute('''INSERT INTO transcripts(filename,roles,segments,title)
                           VALUES('연습.wav','{}','[{"speaker":"S0","text":"마음챙김을 연습"}]','대화 연습')''')
        hit, = self.search.search('마음챙김', {'transcripts'})
        self.assertEqual((hit.title, hit.excerpt), ('대화 연습', '마음챙김을 연습'))
        self.assertEqual(self.search.search('speaker'), [])
        with self.db.session(write=True) as con:
            con.execute("UPDATE transcripts SET segments='[]'")
        self.assertEqual(self.search.search('마음챙김'), [])

    def test_group_roster_updates_and_session_attendance(self):
        self.search.rebuild()
        groups = GroupCounselingRepository(self.db)
        group = groups.save(GroupCounselingInput(name='관계 연습', student_ids=[self.student.id]))
        attendance = GroupAttendanceInput(student_id=self.student.id, name='김가람', attitude='의견을 공유함')
        groups.save_log(GroupLogInput(group_id=group.id, title='둘째 회기', starts_at=self.value.starts_at,
                                      attendance=[attendance]))
        self.assertEqual(len(self.search.search('김가람', ['groups'])), 2)
        self.assertEqual(self.search.search('공유함')[0].owner_id, group.id)
        with self.db.session(write=True) as con:
            con.execute("UPDATE students SET name='이여름' WHERE id=?", (self.student.id,))
        self.assertEqual([h.title for h in self.search.search('이여름', ['groups'])], ['관계 연습'])
        groups.save(GroupCounselingInput(name=group.name), group.id)
        self.assertEqual(self.search.search('이여름', ['groups']), [])
        self.assertEqual([h.title for h in self.search.search('김가람', ['groups'])], ['둘째 회기'])

    def test_calendar_scope_uses_visible_calendars(self):
        calendars = CalendarRepository(self.db)
        calendar = calendars.create(CalendarInput(name='상담실 업무'))
        calendars.save_event(CalendarEventInput(calendar_id=calendar.id, title='방학 준비', starts_at=self.value.starts_at))
        hit, = self.search.search('방학', ['calendar'])
        self.assertEqual(calendars.custom_event(hit.owner_id, hit.record_id).title, '방학 준비')
        calendars.set_visible(calendar.id, False)
        self.assertEqual(self.search.search('방학'), [])
        calendars.set_visible(calendar.id, True)
        self.assertEqual(self.search.search('방학'), [hit])

    def test_backups_exclude_derived_data_and_restored_records_are_searchable(self):
        self.search.rebuild()
        with self.db.session() as con:
            self.assertTrue(partial_backup._check_schema(con).isdisjoint(INDEX_TABLES))
        for kind in ('full', 'counseling_school'):
            with self.subTest(kind=kind):
                backup = create_local_backup(self.db, kind=kind)
                target = Database('target password', self.path.with_name(f'{kind}.db'))
                target.initialize()
                self.addCleanup(target.lock)
                SearchRepository(target).rebuild()
                plan = prepare_restore(target, backup, 'test password', expected_kind=kind)
                try:
                    with plan.candidate.session() as con:
                        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
                        self.assertTrue(tables.isdisjoint(INDEX_TABLES))
                    apply_restore(target, plan, current_password='target password')
                finally:
                    plan.close()
                reopened = Database('target password', target.path)
                self.addCleanup(reopened.lock)
                self.assertEqual(SearchRepository(reopened).search('교우관계')[0].title, self.log.title)
