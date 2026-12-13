import asyncio
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from nicegui import Client, ui

from maeumnarae.core.database import Database
from maeumnarae.core.models import TeacherInput
from maeumnarae.repositories.students.teacher_repo import TeacherRepository
from maeumnarae.views.journals.consultation_view import ConsultationView


async def immediate(func, *args, **kwargs):
    return func(*args, **kwargs)


class ConsultationTeachersTest(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.db = Database('test', Path(folder) / 'teachers.db')
        self.db.initialize()
        self.repo = TeacherRepository(self.db)
        self.client = Client(ui.page('/test-consultation-teachers'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.view = ConsultationView(self.repo)
        with self.client.content, patch.object(ui, 'timer'):
            self.view.build()

    async def test_list_columns_search_and_transfer_filter(self):
        first, moved, second, *others = self.repo.create_many([
            TeacherInput(name='한나래', extension='0071', responsibilities='진로상담', contact='개인 연락처'),
            TeacherInput(name='한나래', extension='인사이동(전출)'),
            TeacherInput(name='한나래', extension='0072', responsibilities='교무'),
            *(TeacherInput(name=f'교사{i:03}') for i in reversed(range(999))),
        ])
        statements = []
        session = self.db.session

        @contextmanager
        def traced_session():
            with session() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(self.db, 'session', traced_session):
            await self.view.reload()
        selects = [' '.join(sql.lower().split()) for sql in statements
                   if sql.lstrip().lower().startswith('select')]
        self.assertEqual(len(selects), 2)
        for sql, offset in zip(selects, (0, 1000)):
            self.assertTrue(sql.startswith('select id, name, extension, responsibilities from teachers '))
            self.assertNotIn('contact', sql)
            self.assertTrue(sql.endswith(f'order by name, id limit 1000 offset {offset}'))
        table = self.view.table
        expected = [*reversed(others), first, second]
        self.assertEqual(table.rows, [
            dict(id=t.id, name=t.name, extension=t.extension or '—', responsibilities=t.responsibilities or '—')
            for t in expected])
        search = next(e for e in self.client.elements.values() if isinstance(e, ui.input))
        fields = [column['field'] for column in table.columns]
        self.assertEqual(fields, ['name', 'extension', 'responsibilities'])
        for query, matches in [('나래', [first, second]), ('0071', [first]), ('진로', [first])]:
            search.value = query
            self.assertEqual(table.filter, query)
            self.assertEqual([r['id'] for r in table.rows if any(table.filter in r[k] for k in fields)],
                             [t.id for t in matches])
            self.assertEqual(self.repo.search(query, exclude_transferred=True), matches)
        table.pagination['page'] = 2
        await self.view._change_transfer_filter(SimpleNamespace(value=False))
        self.assertEqual(table.pagination['page'], 1)
        self.assertEqual([r['id'] for r in table.rows[-3:]], [first.id, moved.id, second.id])
        self.assertEqual(self.repo.list(offset=999), [first, moved, second])

    async def test_late_teacher_detail_cannot_replace_current_selection(self):
        first, second = self.repo.create_many([
            TeacherInput(name='가람', contact='첫 연락처'), TeacherInput(name='나래', contact='둘째 연락처')])
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed(func, *args, **kwargs):
            result = func(*args, **kwargs)
            if func == self.repo.get and args == (first.id,):
                started.set()
                await release.wait()
            return result

        with patch('nicegui.run.io_bound', delayed), patch.object(self.view, 'load_logs') as logs:
            previous = asyncio.create_task(self.view.row_clicked(SimpleNamespace(args=first.id)))
            await asyncio.wait_for(started.wait(), 5)
            await self.view.row_clicked(SimpleNamespace(args=second.id))
            release.set()
            await previous
            logs.assert_awaited_once()
        self.assertEqual(self.view.selected, second)
