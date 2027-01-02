"""축어록의 일지 연결 해제와 재연결."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

from maeumnarae.views.journals import transcript_view
from tests.test_case_management import DatabaseTest, seed, snapshot


class TranscriptLinkTests(DatabaseTest):
    def test_cancel_unlink_and_reconnect(self):
        db = self.open()
        seed(db)
        view = transcript_view.TranscriptView(db, None, None)
        view.draft = view.repo.load(1, 1)
        view.owner = 1
        view.journal_button, view.link_button = Mock(), Mock()
        view.reload = AsyncMock()
        before = snapshot(db)

        async def exercise():
            with patch.object(transcript_view, 'confirm_discard', side_effect=[False, True]) as confirm:
                await view.link_journal()
                self.assertEqual(snapshot(db), before)
                self.assertTrue(view.draft.has_journal)
                view.reload.assert_not_awaited()

                await view.link_journal()
                self.assertEqual(confirm.await_count, 2)
                self.assertIsNone(view.repo.linked_journal(1))
                self.assertIsNone(view.owner)
                self.assertFalse(view.draft.has_journal)
                view.journal_button.set_visibility.assert_called_once_with(False)
                view.link_button.set_text.assert_called_once_with('상담 일지 연결')
                after = snapshot(db)
                for table in ('counseling', 'transcript_audio'):
                    self.assertEqual(after[table], before[table])

            async def select(options, title):
                _, sessions, _ = options
                row = next(item for item in sessions['개인상담'] if item['id'] == 1)
                return dict(kind='개인상담', subject=1, journal=1, created_at=row['created_at'])

            with patch.object(transcript_view, 'choose_journal_link', select):
                await view.link_journal()
                self.assertEqual(view.repo.linked_journal(1), ('개인상담', 1, 1))
                self.assertEqual(view.draft, view.repo.load(1, 1))

        asyncio.run(exercise())
