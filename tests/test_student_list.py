import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from nicegui import Client, ui

from maeumnarae.core.database import Database
from maeumnarae.core.models import CounselingInput, FamilyInput, SpecialEducationInput, StudentInput
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.special_education_repo import (
    SpecialEducationLogRepository, SpecialEducationRepository,
)
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.students.student_list import StudentList
from maeumnarae.views.students.student_view import StudentView


async def immediate(func, *args, **kwargs):
    return func(*args, **kwargs)


class StudentListTest(IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(TemporaryDirectory())
        cls.db = Database('test', Path(folder) / 'students.db')
        cls.db.initialize()
        cls.repo = StudentRepository(cls.db)
        inputs = [StudentInput(name=f'학생{i // 2:04}', grade=1, classroom='가') for i in range(996)]
        for index, group in enumerate(('위험군', '고위험군', '관심군(일반)', '관심군(우선)')):
            inputs[index] = inputs[index].model_copy(update={'risk_group': group})
        inputs.extend(StudentInput(name='이전학생', status=status)
                      for status in ('전학', '자퇴', '조기졸업', '졸업'))
        inputs.append(StudentInput(name='가람', nickname='별빛', gender='여', grade=2, classroom='나',
                                   notes='상세 메모', student_contact='학생 연락처'))
        saved = cls.repo.create_many(inputs)
        cls.target = cls.repo.update_family(saved[-1].id, FamilyInput(
            family_type='가족 정보', guardian_contact='보호자 연락처'))
        cases = SpecialEducationRepository(cls.db)
        cases.save(SpecialEducationInput(student_id=saved[0].id, title='일지 없는 교육', law='교원지위법'))
        case = cases.save(SpecialEducationInput(student_id=cls.target.id, title='교육', law='교원지위법'))
        for _ in range(2):
            SpecialEducationLogRepository(cls.db).create(CounselingInput(
                student_id=cls.target.id, case_id=case.id, title='일지', starts_at=datetime.now(timezone.utc)))

    def setUp(self):
        self.client = Client(ui.page('/test-student-list'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.run.io_bound', immediate))

    async def test_columns_results_search_and_detail(self):
        view = StudentView(self.repo, CounselingRepository(self.db))
        with self.client.content, patch.object(ui, 'timer'):
            view.build()
        listing = view.student_list
        table = listing.table
        search = next(e for e in self.client.elements.values() if isinstance(e, ui.input))
        search.value = '별빛'
        statements = []
        session = self.db.session

        @contextmanager
        def traced_session():
            with session() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(self.db, 'session', traced_session):
            old = self.repo.list(limit=1000) + self.repo.list(limit=1000, offset=1000)
            await listing.reload()
        selects = [' '.join(sql.lower().split()) for sql in statements
                   if sql.lstrip().lower().startswith('select')]
        self.assertEqual([sql.split(' from ')[0] for sql in selects], ['select *'] * 2 + [
            'select id, name, nickname, gender, grade, classroom, status'] * 2)
        self.assertTrue(selects[-1].endswith('limit 1000 offset 1000'))
        self.assertEqual(len(table.rows), 1001)
        self.assertEqual(table.rows, [
            dict(id=s.id, name=s.name, nickname=s.nickname or '—', gender=s.gender or '—',
                 grade=s.grade if s.status == '재학' else s.status, classroom=s.classroom) for s in old])
        self.assertEqual({r['grade'] for r in table.rows[-4:]}, {'전학', '자퇴', '조기졸업', '졸업'})
        self.assertEqual(table.filter, '별빛')
        self.assertEqual([c['field'] for c in table.columns], ['name', 'nickname', 'gender', 'grade', 'classroom'])
        row, = [r for r in table.rows if r['nickname'] == table.filter]
        await listing._select_student(SimpleNamespace(args=row['id']))
        self.assertEqual(view.selected, self.target)

    async def test_student_management_risk_filter(self):
        view = StudentView(self.repo, CounselingRepository(self.db))
        with self.client.content, patch.object(ui, 'timer'):
            view.build()
        self.assertTrue(any(isinstance(e, ui.checkbox) and e.text == '위험관리군'
                            for e in self.client.elements.values()))
        listing = view.student_list
        listing.table.filter = '학생0001'
        listing.table.pagination['page'] = 2
        await listing._change_risk_group_filter(SimpleNamespace(value=True))
        self.assertEqual(len(listing.table.rows), 4)
        self.assertEqual(listing.table.pagination['page'], 1)
        await listing._change_risk_group_filter(SimpleNamespace(value=False))
        self.assertEqual(len(listing.table.rows), 1001)
        self.assertEqual(listing.table.filter, '학생0001')

    async def test_external_referrals_by_school_year(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'referrals.db')
        db.initialize()
        repo = StudentRepository(db)
        first = StudentInput(name='가람', school_year=2025, grade=1, classroom='가')
        student = repo.create(first, external_referrals=['병의원', '민간상담센터'])
        second = first.model_copy(update={'school_year': 2026, 'grade': 2})
        repo.update(student.id, second, external_referrals=['해바라기센터'])
        repo.update(student.id, second)
        view = StudentView(repo, CounselingRepository(db))
        with self.client.content, patch.object(ui, 'timer'):
            view.build()
            await view.load_profile(student.id)
            chips = [e.text for e in self.client.elements.values() if isinstance(e, ui.chip)]
            self.assertEqual(chips, ['해바라기센터', '병의원', '민간상담센터'])
            async def open_editor():
                with self.client.content:
                    await view.open_editor(view.selected)

            editor = asyncio.create_task(open_editor())
            await asyncio.sleep(0)
            elements = self.client.elements.values()
            year = next(e for e in elements if isinstance(e, ui.number) and e.label == '*학년도')
            referrals = next(e for e in elements if isinstance(e, ui.select) and e.label == '외부 연계')
            self.assertEqual(referrals.value, ['해바라기센터'])
            year.value = 2027
            self.assertEqual(referrals.value, [])
            year.value = 2025
            self.assertEqual(referrals.value, ['병의원', '민간상담센터'])
            next(e for e in elements if isinstance(e, ui.dialog)).submit(None)
            await editor
        repo.update(student.id, first, external_referrals=[])
        self.assertEqual([e.external_referrals for e in repo.enrollments(student.id)], [('해바라기센터',), ()])

    async def test_profile_badge_after_upgrade_edit_and_clear(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'profile.db')
        db.initialize()
        repo = StudentRepository(db)
        original = StudentInput(name='가람', nickname='별빛', gender='여', grade=2, classroom='나')
        student_id = repo.create(original).id
        with db.session(write=True) as con:
            con.execute('ALTER TABLE student_enrollments DROP COLUMN external_referrals')
            con.execute('ALTER TABLE students DROP COLUMN risk_group')
            con.execute('PRAGMA user_version=9')
        db.initialize()
        self.assertIsNone(repo.get(student_id).risk_group)
        view = StudentView(repo, CounselingRepository(db))
        with self.client.content, patch.object(ui, 'timer'):
            view.build()
        groups = {'위험군': 'orange', '고위험군': 'red', '관심군(일반)': 'orange', '관심군(우선)': 'red'}
        for group in [*groups, None]:
            with self.subTest(group=group):
                repo.update(student_id, StudentInput(**dict(original.model_dump(), risk_group=group)))
                await view.load_profile(student_id)
                self.assertEqual(view.selected.risk_group, group)
                labels = {e.text: e for e in self.client.elements.values() if isinstance(e, ui.label)}
                self.assertTrue({'별빛', '여'} <= labels.keys())
                self.assertEqual(labels.keys() & groups.keys(), {group} if group else set())
                if group:
                    self.assertIn(f'bg-{groups[group]}-100', labels[group].classes)

    async def test_filter_and_late_second_batch(self):
        listing = StudentList(self.repo)
        with self.client.content:
            listing.build(autoload=False, special_education_filter=True)
        pending = asyncio.Event()
        release = asyncio.Event()

        async def delayed(func, **kwargs):
            rows = func(**kwargs)
            if kwargs['offset'] == 1000:
                pending.set()
                await release.wait()
            return rows

        with patch('nicegui.run.io_bound', delayed):
            previous = asyncio.create_task(listing.reload())
            await asyncio.wait_for(pending.wait(), 5)
            listing.table.pagination['page'] = 2
            await listing._change_special_education_filter(SimpleNamespace(value=True))
            release.set()
            await previous
        self.assertEqual(listing.table.pagination['page'], 1)
        self.assertEqual(self.repo.list(has_special_education_logs=True), [self.target])
        self.assertEqual([row['id'] for row in listing.table.rows], [self.target.id])
        await listing._change_special_education_filter(SimpleNamespace(value=False))
        self.assertEqual(len(listing.table.rows), 1001)
