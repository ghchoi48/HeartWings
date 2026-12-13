import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.views.home import dashboard_layout as layout
from maeumnarae.widgets import WIDGETS


class DashboardTests(unittest.TestCase):
    def test_legacy_layouts(self):
        for old in ([], [{'kind': 'memo', 'span': 1}, {'kind': 'memo', 'span': 2}],
                    [{'kind': 'memo', 'width': 7, 'height': 280, 'grid': 'square'}],
                    [{'id': 'A', 'kind': 'memo', 'width': 15, 'height': 300, 'grid': 'square48', 'x': 1, 'y': 3},
                     {'id': 'B', 'kind': 'memo', 'width': 13, 'height': 160, 'grid': 'square48', 'x': 16, 'y': 3}]):
            with self.subTest(old=old):
                state = layout.migrate(old, {}, HomeRepository.normalize_layout)
                layout.validate_dashboard(state, WIDGETS)
                for columns in layout.COLUMNS:
                    cards = layout.project(state['layouts']['24'], columns)
                    layout.validate(cards, columns, state['instances'])
                    added = layout.first_free(cards, columns, (8, 9), 'new')
                    layout.validate([*cards, added], columns, {**state['instances'], 'new': 'memo'})

    def test_rejects_invalid_client_geometry(self):
        card = dict(id='A', x=0, y=0, w=6, h=5)
        instances = {'A': 'memo', 'B': 'memo'}
        for other in (dict(card, id='B'), dict(card, y=6), dict(card, id='B', x=True),
                      dict(card, id='B', x=1), dict(card, id='B', h=41)):
            with self.assertRaises(ValueError):
                layout.validate([card, other], 6, instances)
        with self.assertRaises(ValueError):
            layout.validate([card], 6, instances)

    def test_encrypted_migration_and_conflict(self):
        with TemporaryDirectory() as folder:
            db = Database('testing', Path(folder) / 'sample.db')
            db.initialize()
            repo = HomeRepository(db)
            old = dict(layout=[dict(id='memo_2', kind='memo', span=1)], todos=[], next_todo_id=1,
                       notes={'memo_2': '<b>note</b>'}, widget_todo_lists={'todo_2': 1},
                       default_sizes={'memo': dict(width=10, height=320, grid='square48')})
            with db.session(write=True) as conn:
                conn.execute('INSERT INTO home_widget_state VALUES (1, ?)', (json.dumps(old),))
            original = repo.dashboard()
            self.assertEqual(original['sizes']['memo'], [5, 8])
            self.assertEqual(repo.note('memo_2'), '<b>note</b>')
            self.assertEqual(HomeRepository(db).dashboard(), original)
            edited = deepcopy(original)
            edited['layouts']['6'] = layout.project(edited['layouts']['24'], 6)
            edited['layouts']['6'][0]['h'] += 1
            saved = repo.save_dashboard(edited)
            with self.assertRaises(DatabaseError):
                repo.save_dashboard(original)
            self.assertEqual(HomeRepository(db).dashboard(), saved)
            self.assertEqual(repo._read()['widget_todo_lists'], {'todo_2': 1})
            self.assertEqual(repo.widget_sizes()['memo'], {'width': 10, 'height': 320})
            repo.save_layout(repo.layout())
            self.assertEqual(repo.dashboard()['layouts'], saved['layouts'])
            self.assertEqual(db.topic_versions(('todo',)), (0,))
            repo.add_todo('sample')
            self.assertEqual(db.topic_versions(('todo',)), (1,))
            broken = dict(old, layout=[dict(kind='memo', width=100)])
            with db.session(write=True) as conn:
                conn.execute('UPDATE home_widget_state SET payload=?', (json.dumps(broken),))
            with self.assertRaises(DatabaseError):
                HomeRepository(db).dashboard()
            with db.session() as conn:
                self.assertEqual(json.loads(conn.execute('SELECT payload FROM home_widget_state').fetchone()[0]), broken)


if __name__ == '__main__':
    unittest.main()
