"""상담목표 서식은 실제 사례 자료와 분리된 개인 설정이다."""

import json
from collections import Counter

from maeumnarae.core import live_database as live
from maeumnarae.core.case_models import GOAL_AREAS, CaseGoalInput, GoalTemplateInput
from maeumnarae.core.database import ConflictError, Database, DatabaseError
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import GoalTemplateRepository
from maeumnarae.services.case_management.goal_templates import examples, matches
from maeumnarae.services.data_management import backup_files, independent_backup, partial_backup
from maeumnarae.services.data_management.database_maintenance import reset_counseling_data, soft_reset_database
from tests.test_case_management import DatabaseTest, PASSWORD, seed


class GoalTemplateTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.repo = GoalTemplateRepository(self.db)

    def test_examples_and_allowlist(self):
        items = examples()
        counts = Counter(item.area for item in items)
        self.assertEqual(set(counts), set(GOAL_AREAS) - {'기타'})
        self.assertTrue(all(2 <= n <= 3 for n in counts.values()))
        self.assertEqual(len({item.name for item in items}), len(items))
        for item in items:
            self.assertTrue(item.indicator and item.intervention)
            self.assertTrue(matches(item, 'default', item.area, item.name))
            self.assertFalse(matches(item, 'mine', '', ''))
            self.assertEqual(set(item.model_dump()), {'area', 'name', 'goal', 'indicator', 'intervention',
                                                      'evaluation', 'direction'})
        self.assertTrue(any(matches(item, 'all', '불안과 긴장', '발표  긴장') for item in items))
        for key in ('student_id', 'case_id', 'notes', 'desired_change', 'next_plan', 'score', 'target',
                    'baseline', 'set_on', 'review_on', 'counseling_id', 'evidence'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                GoalTemplateInput.model_validate({**items[0].model_dump(), key: '비공개 표식'})
        with self.assertRaises(ValueError):
            self.repo.save(CaseGoalInput(goal='실제 학생 목표'))
        self.assertEqual(self.repo.list(), [])
        with self.db.session() as con:
            self.assertFalse(con.execute("SELECT 1 FROM sqlite_master WHERE name='goal_templates'").fetchone())

    def test_personal_edits_conflicts_and_reset_scope(self):
        seed(self.db)
        item = examples()[0]
        first = self.repo.save(item)
        duplicate = self.repo.save(item.model_copy(update={'name': '다른 이름'}))
        self.assertNotEqual(duplicate.template_id, first.template_id)
        updated = self.repo.save(item.model_copy(update={'goal': '변경한 목표'}), first)
        self.assertEqual(updated.template_version, 2)
        with self.assertRaises(ConflictError):
            self.repo.save(item, first)
        with self.assertRaises(ConflictError):
            self.repo.delete(first)
        with self.assertRaises(ConflictError):
            self.repo.save(item)
        self.repo.delete(duplicate)
        reset_counseling_data(self.db)
        with self.assertRaises(DatabaseError):
            self.repo.save(item, updated)
        db = self.open(create=False)
        self.assertEqual(GoalTemplateRepository(db).list(), [updated])
        soft_reset_database(db, '새 담당자')
        self.assertEqual(GoalTemplateRepository(self.open(create=False)).list(), [])

    def test_personal_backup_and_restore_scopes(self):
        source = self.upgraded_v11()
        original = GoalTemplateRepository(source).save(examples()[0])
        self.check_local_backups(source, self.db, 'personal', ['goal_templates'])
        for kind in ('personal', 'counseling_school', 'full'):
            with self.subTest(kind=kind):
                target = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                                 recovery_material=live.issue_recovery_material(PASSWORD))
                self.addCleanup(target.lock)
                seed(target)
                saved = GoalTemplateRepository(target).save(examples()[1])
                data = CaseDataRepository(target, CaseRepository(target).summaries(1)[-1])
                goal = data.save_goal(CaseGoalInput(goal='원래 목표'))
                path = independent_backup.create(source, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
                plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                self.assertEqual('상담목표 서식' in plan.summary['counts'], kind != 'counseling_school')
                backup_files.apply_restore(target, plan, current_password=PASSWORD)
                restored = self.open(kind, create=False)
                self.integrity(restored)
                self.assertEqual(GoalTemplateRepository(restored).list(),
                                 [saved if kind == 'counseling_school' else original])
                data = CaseDataRepository(restored, CaseRepository(restored).summaries(1)[-1])
                self.assertEqual(data.goals(), [goal] if kind == 'personal' else [])

    def test_old_personal_backup_and_invalid_template(self):
        source = self.open('legacy', legacy=True)
        for version in (2, 3):
            if version == 2:
                path = self.root / 'old-personal.db'
                path.write_bytes(partial_backup.create_partial_backup(source, 'personal'))
            else:
                path = backup_files.create_local_backup(source, kind='personal')
            old = Database(PASSWORD, path)
            with old.session(write=True) as con:
                manifest = json.loads(con.execute('SELECT payload FROM partial_backup').fetchone()[0])
                del manifest['goal_templates']
                con.execute('UPDATE partial_backup SET payload=?', (json.dumps(manifest),))
            old.lock()
            plan = backup_files.prepare_restore(self.db, path, PASSWORD, expected_kind='personal')
            try:
                self.assertFalse(GoalTemplateRepository(plan.candidate).list())
            finally:
                plan.close()
        GoalTemplateRepository(source).save(examples()[0])
        path = backup_files.create_local_backup(source, kind='personal')
        bad = Database(PASSWORD, path)
        with bad.session(write=True) as con:
            index = partial_backup.COLUMNS['goal_templates'].index('evaluation')
            con.execute("""UPDATE partial_rows SET payload=json_set(payload,?,'unsupported')
                           WHERE table_name='goal_templates'""", (f'$[{index}]',))
        bad.lock()
        with self.assertRaises(DatabaseError):
            backup_files.prepare_restore(self.db, path, PASSWORD, expected_kind='personal')
        self.assertFalse(self.repo.list())
