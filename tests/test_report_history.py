"""STEP 10. 합성 자료와 임시 SQLCipher DB에서 복구, 버전, 동시성, 백업을 검사한다."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from unittest.mock import patch

from maeumnarae.core import database as schema, live_database as live
from maeumnarae.core.case_models import CaseReportInput, FollowupInput, VersionNote
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.journals.report_draft_repo import ReportDraftRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.case_management.report_diff import changed_span, differences
from maeumnarae.services.data_management import backup_files, independent_backup, partial_backup, partial_backup_files
from maeumnarae.services.data_management.restore_source import full_columns
from tests.test_case_management import DatabaseTest, PASSWORD, report, seed, snapshot
from tests.test_report_engine import filled


def html(text, kind='intake'):
    return CaseReportInput(kind=kind, html=text, format='legacy_html', status='in_progress')


class HistoryTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.cases = CaseRepository(self.db)
        self.student = StudentRepository(self.db).get(1)
        self.case = self.cases.summaries(1)[-1]
        self.repo = CaseReportRepository(self.db, self.case)

    def save(self, document, expected, revision, **kwargs):
        return self.cases.save_document(self.student, expected.title, document, expected=expected,
                                        generation=self.db.session_generation, revision=revision, **kwargs)

    def test_all_kinds_and_modes_restore_as_new_and_skip_duplicates(self):
        case = self.case
        CaseDataRepository(self.db, case).save_followup(FollowupInput(plan='일정 보존', counseling_id=1))
        before = snapshot(self.db, ['case_followups', 'counseling', 'case_states'])
        note = VersionNote(change_reason='면담 후 수정', counseling_id=1)
        for kind in ('intake', 'formulation', 'closing'):
            for mode in ('structured', 'legacy_html'):
                with self.subTest(kind=kind, mode=mode):
                    def value(text):
                        if mode == 'legacy_html':
                            return html(text, kind)
                        return CaseReportInput.from_form(filled(kind).updated({'title': text}))
                    case, one = self.save(value('첫 저장'), case, int(mode == 'legacy_html'), note=note)
                    case, two = self.save(value('두 번째'), case, one.revision)
                    case, same = self.save(value('두 번째'), case, two.revision, note=note)
                    self.assertEqual(two, same)
                    versions = self.repo.versions(kind, mode, limit=1)
                    self.assertEqual(versions, [(one.revision, one.updated_at, note.change_reason, 1)])
                    self.assertEqual(self.repo.version(kind, mode, one.revision), one)
                    restored = self.repo.restore(kind, mode, one.revision, revision=two.revision)
                    self.assertEqual(restored.revision, two.revision + 1)
                    self.assertEqual(restored.change_reason, f'버전 {one.revision} 복원')
                    self.assertEqual(restored.counseling_id, 1)
                    self.assertEqual((restored.html, restored.data), (one.html, one.data))
                    self.assertEqual(self.repo.history(kind, mode)[:2], [two, one])
                    self.assertEqual(self.repo.restore(kind, mode, one.revision, revision=restored.revision), restored)
                    with self.assertRaises(ConflictError):
                        self.repo.restore(kind, mode, two.revision, revision=two.revision)
                    case = self.cases.summaries(1)[-1]
        self.assertEqual(snapshot(self.db, before), before)
        self.integrity(self.db)

    def test_safe_field_and_text_comparison(self):
        old = html('<p>가<b>나</b></p><script>숨은값</script><a href="https://secret.test">다</a>')
        self.assertFalse(differences(old, html('가나<br>다')))
        diff, = differences(old, html('<img src=x onerror=bad>바뀜 &amp; &lt;안내&gt;'))
        self.assertEqual((diff.before, diff.after), ('가나\n다', '바뀜 & <안내>'))
        self.assertEqual(changed_span('가나다', '가라다'), (1, 1))
        self.assertEqual(changed_span('반복' * 50000, '반복' * 50001), (100000, 0))
        first = CaseReportInput.from_form(filled())
        other = CaseReportInput.from_form(filled().updated(dict(flag=True, score=3, grid=[{'a': '변경'}])))
        changes = {row.label.split(' · ')[-1]: (row.before, row.after) for row in differences(first, other)}
        self.assertEqual(changes['확인'], ('아니요', '예'))
        self.assertEqual(changes['척도'], ('0', '3'))
        self.assertIn('첫 선택 · 변경', changes['표'][1])
        self.assertNotIn('자동 정보', changes)
        self.assertEqual(len(differences(report(), report('수정'))), 1)
        with self.assertRaises(ValueError):
            differences(old, first)

    def test_session_owner_deletion_and_private_search(self):
        repo = self.repo
        self.assertEqual(list(repo.sessions()), [1])
        with self.assertRaises(ConflictError):
            self.save(html('금지'), self.case, 1, note=VersionNote(counseling_id=2))
        one = repo.save(report('과거표식'), note=VersionNote(change_reason='사유표식', counseling_id=1))
        repo.save(report('현재표식'), revision=one.revision, note=VersionNote(counseling_id=1))
        repo.save_draft(html('임시표식'), 'a', base_revision=1, case_title='제목표식')
        pending = ReportDraftRepository(self.db, None, student=self.student)
        pending.save_draft(html('등록전표식'), 'b', base_revision=1)
        search = SearchRepository(self.db)
        self.assertTrue(search.search('현재표식'))
        for word in ['과거표식', '사유표식', '임시표식', '제목표식', '등록전표식']:
            self.assertFalse(search.search(word))
            self.assertNotIn(word.encode(), self.db.path.read_bytes())
        with self.assertRaises(DatabaseError), self.db.session(write=True) as con:
            con.execute('UPDATE case_report_versions SET counseling_id=3')
        delete = DeletionRepository(self.db)
        delete.delete('counseling', 1)
        self.assertIsNone(repo.history('closing', 'structured')[0].counseling_id)
        self.assertIsNone(repo.get('closing', 'structured').counseling_id)
        delete.delete('case', self.case.id)
        with self.assertRaises(NotFoundError):
            repo.save_draft(html('삭제 후'), 'c', base_revision=1)
        self.assertEqual(pending.draft_count('intake'), 1)
        delete.delete('student', 1)
        self.assertFalse(any(snapshot(self.db, ['case_reports', 'case_report_drafts', 'case_report_versions']).values()))
        self.integrity(self.db)

    def test_concurrent_save_and_recovery_claim(self):
        repo = self.repo
        draft = repo.save_draft(html('편집'), 'old', base_revision=1)
        start = Barrier(2)

        def write(text):
            start.wait(timeout=5)
            try:
                return self.save(html(text), self.case, 1)
            except ConflictError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, ('하나', '둘')))
        self.assertEqual(results.count(None), 1)
        case, saved = next(result for result in results if result)
        self.assertEqual(saved.revision, 2)
        with self.assertRaises(ConflictError):
            repo.recover(draft, 'wrong', 1)
        recovered = repo.recover(draft, 'new', 2)
        with self.assertRaises(ConflictError):
            repo.recover(draft, 'stale', 2)
        with self.assertRaises(ConflictError):
            repo.save_draft(html('늦은 응답'), 'old', base_revision=1, revision=1)
        with self.assertRaises(ConflictError):
            self.save(html('과거'), self.case, 1, draft=draft)
        self.assertEqual(repo.drafts('intake'), [recovered])
        self.save(html('편집'), case, 2, draft=recovered)
        self.assertEqual(repo.history('intake', 'legacy_html')[0], saved)
        self.assertFalse(repo.drafts('intake'))

    def test_crash_after_commit_reopen_and_restore(self):
        self.db.lock()
        # 저장 직후 정상 종료 절차 없이 프로세스를 끝낸다. 디스크에는 암호화 DB만 쓴다.
        source = """
import os, sys
from tests.test_case_management import live, PASSWORD, CaseRepository, CaseReportRepository, report
db = live.open_live_database(PASSWORD, sys.argv[1], create=False)
repo = CaseReportRepository(db, CaseRepository(db).summaries(1)[-1])
repo.save_draft(report('강제종료표식'), 'crash', base_revision=0)
os._exit(23)
"""
        result = subprocess.run([sys.executable, '-B', '-c', source, str(self.db.path)],
                                cwd=Path(__file__).resolve().parents[1], timeout=20)
        self.assertEqual(result.returncode, 23)
        db = self.open(create=False)
        repo = CaseReportRepository(db, self.case)
        draft, = repo.drafts('closing')
        self.assertEqual(draft.data.values['memo'][0], '강제종료표식')
        self.assertIsNone(repo.get('closing', 'structured'))
        self.assertFalse(repo.history('closing', 'structured'))
        self.assertNotIn('강제종료표식'.encode(), db.path.read_bytes())

    def test_backup_metadata_and_draft_owners(self):
        self.repo.save(report('이전'), note=VersionNote(change_reason='사유', counseling_id=1))
        self.repo.save(report(), revision=1, note=VersionNote(change_reason='현재', counseling_id=1))
        self.repo.save_draft(html('등록 후'), 'abc', base_revision=1, case_title='변경')
        ReportDraftRepository(self.db, None, student=self.student).save_draft(
            html('등록 전'), 'abc', base_revision=1, case_title='신규')
        before = snapshot(self.db, ['case_reports', 'case_report_versions', 'case_report_drafts'])
        target = self.open('target')
        for kind in ('full', 'counseling_school', 'personal'):
            path = independent_backup.create(self.db, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
            self.assertNotIn('등록 전'.encode(), path.read_bytes())
            restore = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
            try:
                self.integrity(restore.candidate)
                result = snapshot(restore.candidate, before)
                if kind == 'personal':
                    self.assertFalse(any(result.values()))
                else:
                    self.assertEqual(result, before)
            finally:
                restore.close()

    def test_v16_upgrade_with_draft_and_history(self):
        ddl = tuple(sql for sql in schema.SCHEMA if sql not in (*schema.REPORT_SCHEMA, *schema.TEMPLATE_SCHEMA, *schema.DIAGRAM_SCHEMA))
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=16), patch.object(live, 'SCHEMA_VERSION', 16), \
                patch.multiple(partial_backup, SCHEMA_VERSION=16, COLUMNS=full_columns(16)), \
                patch.object(partial_backup_files, 'SCHEMA_VERSION', 16):
            old = self.open('old', legacy=True)
            seed(old)
            case = CaseRepository(old).summaries(1)[-1]
            repo = CaseReportRepository(old, case)
            repo.save(report('과거'))
            repo.save(report(), revision=1)
            with old.session(write=True) as con:
                con.execute("""INSERT INTO case_report_drafts SELECT 'before',2,case_id,kind,format,status,
                               template_id,template_version,schema_version,data_json,NULL,3,created_at,updated_at,
                               author FROM case_reports""")
            partial = backup_files.create_local_backup(old, kind='counseling_school')
            packed = self.root / 'legacy.db'
            packed.write_bytes(partial_backup.create_partial_backup(old, 'counseling_school'))
            old.lock()

        def check(db):
            self.integrity(db)
            repo = CaseReportRepository(db, case)
            draft, = repo.drafts('closing')
            self.assertEqual((draft.case_id, draft.case_title, draft.student_id, draft.revision), (1, None, None, 3))
            self.assertEqual(draft.data, report().data)
            self.assertEqual(repo.history('closing', 'structured')[0].change_reason, '')
            self.assertIsNone(repo.get('closing', 'structured').counseling_id)
        for path in (old.path, partial, packed):
            plan = backup_files.prepare_restore(self.db, path, PASSWORD,
                                                expected_kind='full' if path == old.path else 'counseling_school')
            try:
                check(plan.candidate)
            finally:
                plan.close()
        check(self.open('old', create=False, legacy=True))

    def test_flat_boolean_and_number_and_recreated_form_history(self):
        first = report()
        left = first.model_copy(update={'data': first.data.model_copy(update={'values': {'memo': False}})})
        right = first.model_copy(update={'data': first.data.model_copy(update={'values': {'memo': 0}})})
        self.repo.save(left)
        self.assertEqual(self.repo.save(right, revision=1).revision, 2)
        self.repo.delete_structured('closing', 2)
        self.assertEqual(self.repo.restore('closing', 'structured', 1, revision=0).revision, 3)
        self.assertIs(self.repo.get('closing', 'structured').data.values['memo'], False)
        self.assertIs(type(self.repo.version('closing', 'structured', 2).data.values['memo']), int)
        self.assertEqual(len(self.repo.history('closing', 'structured')), 2)
