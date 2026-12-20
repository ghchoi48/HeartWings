import asyncio
import json
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from nicegui import Client, ui
from nicegui.testing.user_interaction import UserInteraction

from maeumnarae.core import program_info
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.dates import current_school_year
from maeumnarae.core.models import CounselingCaseInput, CounselingInput
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.core.models import EducationEventInput, GroupCounselingInput, SchoolSettings, StudentInput
from maeumnarae.repositories.journals.education_event_repo import EducationEventRepository
from maeumnarae.repositories.journals.group_counseling_repo import GroupCounselingRepository
from maeumnarae.repositories.journals.transcript_repo import Transcript, TranscriptRepository
from maeumnarae.repositories.reports.journal_export_repo import JournalExportRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.journals.consultation_view import ConsultationView
from maeumnarae.views.journals.counseling_view import CounselingView
from maeumnarae.views.journals.group_counseling_view import GroupCounselingView
from maeumnarae.views.journals.journal_pagination import PAGE_SIZE, load_page
from maeumnarae.views.journals.psychological_test_view import PsychologicalTestView
from maeumnarae.views.journals.special_education_view import SpecialEducationView
from maeumnarae.views.journals.transcript_window import ESTIMATED_HEIGHT, INITIAL_ROWS, OVERSCAN
from maeumnarae.views.reports.journal_export_view import JournalExportView
from maeumnarae.views.reports import journal_export_view, journal_period_inputs, journal_print_view
from maeumnarae.views.settings import ai_settings_view, export_settings_view, settings_view
from maeumnarae.views.shell import app_layout


class PaginationTest(TestCase):
    def test_boundaries(self):
        size = PAGE_SIZE
        for total, requested, expected, pages in [
            (0, size, 0, 1), (1, -size, 0, 1), (size, size, 0, 1),
            (size + 1, size, size, 2), (2 * size, 3 * size, size, 2),
            (2 * size + 1, 3 * size, 2 * size, 3),
        ]:
            with self.subTest(total=total):
                records = Mock(return_value=[])
                self.assertEqual(load_page(records, lambda: total, requested), ([], expected, pages))
                records.assert_called_once_with(limit=size, offset=expected)


async def immediate(func, *args, **kwargs):
    return func(*args, **kwargs)


class DelayedTranscriptRepository(TranscriptRepository):
    """테스트에서 응답 시점을 제어하되 키와 revision은 임시 DB에서 확인한다."""

    def __init__(self, database):
        super().__init__(database)
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.snapshots = []
        self.error = None

    async def io_bound(self, func, *args):
        if func == self.save:
            owner, created_at, draft = args
            self.snapshots.append(draft)
            self.started.set()
            await self.release.wait()
            if self.error:
                raise self.error
            return self.save(owner, created_at, draft)
        return func(*args)


class LazyTranscriptTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.db = Database('synthetic', folder / 'transcripts.db')
        self.db.initialize()
        self.addCleanup(self.db.lock)
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.timer = self.enterContext(patch.object(ui, 'timer'))
        for name in ('HomeView', 'CalendarWindow', 'AutoLock', 'AutomaticBackupMonitor',
                     'GroupCounselingView', 'ConsultationView', 'SpecialEducationView',
                     'CounselingView', 'PsychologicalTestView'):
            self.enterContext(patch.object(app_layout, name))
        for view in (app_layout.CounselingView, app_layout.PsychologicalTestView):
            view.return_value.editor_open = view.return_value.editor_saving = False
        app_layout.CounselingView.return_value.report_open = False
        self.client = Client(ui.page('/test-lazy-transcripts'))
        repo = Mock(database=self.db)
        self.layout = app_layout.AppLayout(repo, repo, repo, on_lock=AsyncMock())
        self.view = self.layout.transcripts
        self.overview = self.enterContext(patch.object(self.view.repo, 'overview', wraps=self.view.repo.overview))
        with self.client.content:
            self.layout.build(ui.column(), ui.column(), ui.column())
        self.assertFalse(list(self.layout.panels['transcripts'].descendants()))
        self.assertFalse(self.list_timers())
        self.overview.assert_not_called()

    async def asyncTearDown(self):
        if not self.client.is_deleted:
            self.client.delete()
            await asyncio.sleep(0)

    def list_timers(self):
        return [call for call in self.timer.call_args_list if call.args[1] == self.view.reload]

    async def first_list(self):
        await self.layout.navigate('transcripts')
        await self.layout.navigate('transcripts')
        timer, = self.list_timers()
        self.assertTrue(timer.kwargs['once'])
        self.overview.assert_not_called()
        await timer.args[1]()
        self.overview.assert_called_once()

    def delay_saves(self):
        repo = DelayedTranscriptRepository(self.db)
        self.view.repo = repo
        self.view.owner = self.view.created_at = None
        self.view.draft = Transcript('test.wav', {'1': '상담자'}, [segment('처음')], title='가상 축어록')
        with self.client.content:
            self.view.review = ui.column()

        self.enterContext(patch('nicegui.run.io_bound', repo.io_bound))
        return repo

    async def test_save_coalesces_input_and_drains_edits_before_lock(self):
        repo = self.delay_saves()
        draft = self.view.draft
        self.view.schedule_save()
        pending = self.view.save_task
        draft.segments[0]['text'] = '대기 중 입력'
        self.view.schedule_save()
        self.assertIs(self.view.save_task, pending)
        await asyncio.wait_for(repo.started.wait(), 2)
        draft.segments[0]['text'] = '저장 중 입력'
        draft.roles['1'] = '내담자1'
        self.view.schedule_save()
        self.assertIs(self.view.save_task, pending)
        locking = asyncio.create_task(self.layout.lock_database())
        await asyncio.sleep(0)
        self.layout.on_lock.assert_not_awaited()
        draft.title = '잠금 직전 입력'
        self.view.schedule_save()
        repo.release.set()
        await asyncio.wait_for(asyncio.gather(pending, locking), 3)
        self.layout.on_lock.assert_awaited_once()
        self.assertIsNone(self.view.draft)
        self.assertIsNone(self.view.save_task)
        first, last = repo.snapshots
        self.assertEqual((first.id, first.revision, first.title), (None, 0, '가상 축어록'))
        self.assertEqual(first.segments, [segment('대기 중 입력')])
        self.assertEqual(first.roles, {'1': '상담자'})
        self.assertEqual((last.id, last.revision), (draft.id, 1))
        self.assertEqual(len(repo.overview()), 1)
        saved = repo.load(None, draft.id)
        self.assertEqual((saved.title, saved.revision), ('잠금 직전 입력', 2))
        self.assertEqual(saved.roles, {'1': '내담자1'})
        self.assertEqual(saved.segments, [segment('저장 중 입력')])

    async def test_late_save_does_not_replace_next_draft(self):
        repo = self.delay_saves()
        self.view.reload = AsyncMock()
        self.view.schedule_save()
        previous = self.view.save_task
        await asyncio.wait_for(repo.started.wait(), 2)
        self.view.close()
        current = self.view.draft = Transcript('next.wav', {}, [], title='다음 초안')
        self.view.schedule_save()
        scheduled = self.view.save_task
        repo.release.set()
        await asyncio.wait_for(previous, 2)
        self.assertIsNone(current.id)
        self.assertEqual(current.revision, 0)
        self.assertIsNone(self.view.saved_state)
        self.view.reload.assert_not_awaited()
        await asyncio.wait_for(scheduled, 2)
        self.view.reload.assert_awaited_once()
        self.assertEqual(repo.load(None, current.id).title, '다음 초안')
        self.assertFalse(self.view.has_unsaved_changes())

    async def test_failed_save_preserves_pending_edits_for_retry(self):
        repo = self.delay_saves()
        repo.error = DatabaseError('가상 저장 오류')
        with patch.object(ui, 'notify') as notify:
            self.view.schedule_save()
            await asyncio.wait_for(repo.started.wait(), 2)
            self.view.draft.segments[0]['text'] = '마지막 입력'
            self.view.schedule_save()
            repo.release.set()
            await self.view.save_task
            notify.assert_called_once_with('축어록 자동 저장에 실패했습니다. 가상 저장 오류', type='negative')
        self.assertTrue(self.view.has_unsaved_changes())
        self.assertIsNone(self.view.draft.id)
        self.assertEqual(self.view.draft.revision, 0)
        self.assertIsNone(self.view.saved_state)
        repo.error = None
        await self.view.flush_changes(self.view.ticket)
        self.assertFalse(self.view.has_unsaved_changes())
        self.assertEqual(len(repo.overview()), 1)
        self.assertEqual(repo.load(None, self.view.draft.id).segments, [segment('마지막 입력')])

    async def test_late_failure_does_not_notify_next_draft(self):
        repo = self.delay_saves()
        repo.error = DatabaseError('이전 초안 오류')
        with patch.object(ui, 'notify') as notify:
            self.view.schedule_save()
            pending = self.view.save_task
            await asyncio.wait_for(repo.started.wait(), 2)
            self.view.close()
            self.view.draft = Transcript('next.wav', {}, [], title='다음 초안')
            repo.release.set()
            await asyncio.wait_for(pending, 2)
            notify.assert_not_called()
        self.assertIsNone(self.view.draft.id)
        self.assertTrue(self.view.has_unsaved_changes())

    async def test_other_window_conflict_preserves_local_and_saved_versions(self):
        repo = self.delay_saves()
        other = TranscriptRepository(self.db)
        key = other.save(None, None, self.view.draft)
        draft = self.view.draft = repo.load(None, key)
        original = self.view.saved_state = self.view.review_state(draft)
        draft.title = '내 편집'
        with patch.object(ui, 'notify') as notify:
            self.view.schedule_save()
            await asyncio.wait_for(repo.started.wait(), 2)
            remote = other.load(None, key)
            remote.title = '다른 창 편집'
            other.save(None, None, remote)
            repo.release.set()
            await self.view.save_task
            notify.assert_called_once_with('축어록 자동 저장에 실패했습니다. 축어록이 변경되었습니다. 다시 열어 주세요.',
                                           type='negative')
        self.assertEqual(self.view.saved_state, original)
        self.assertTrue(self.view.has_unsaved_changes())
        self.assertEqual((draft.title, draft.revision), ('내 편집', 1))
        self.assertEqual(other.load(None, key).title, '다른 창 편집')
        self.view.close()

    async def test_client_delete_flushes_pending_input_once(self):
        repo = self.delay_saves()
        self.view.schedule_save()
        pending = self.view.save_task
        self.view.draft.title = '종료 직전 입력'
        closed = asyncio.Event()
        close = self.view.close

        def close_and_signal():
            close()
            closed.set()

        with patch.object(self.view, 'close', close_and_signal):
            self.client.delete()
            await asyncio.wait_for(repo.started.wait(), 2)
            self.assertFalse(closed.is_set())
            repo.release.set()
            await asyncio.wait_for(closed.wait(), 2)
        await pending
        self.assertEqual(len(repo.snapshots), 1)
        self.assertEqual([row['title'] for row in repo.overview()], ['종료 직전 입력'])
        self.assertIsNone(self.view.draft)
        self.assertIsNone(self.view.save_task)

    async def journal_click(self, owner, label):
        await self.layout.navigate('groups')
        self.layout.group_view.select_group = AsyncMock()
        self.layout.group_view.open_editor = AsyncMock()
        files = ui.column()
        files.repository = SimpleNamespace(record_id=owner)
        self.close_editor = AsyncMock(return_value=True)
        with files:
            self.layout.group_view.transcripts.journal_buttons('집단상담', files, self.close_editor)
        await self.timer.call_args.args[1]()
        button = next(e for e in files.descendants() if isinstance(e, ui.button) and e.text == label)
        self.assertTrue(button.visible)
        UserInteraction(SimpleNamespace(client=self.client), {button}, label).click()
        await asyncio.sleep(0)

    async def finish_conversion(self):
        self.view.filename, self.view.title = 'test.wav', '새 축어록'
        self.view.progress_dialog = ui.dialog()
        self.view.progress_dialog.open()
        events = SimpleQueue()
        events.put({'segments': []})
        await self.view.consume(events)

    async def test_home_and_journals_share_unloaded_view(self):
        with self.client.content:
            for page in ('counseling', 'groups', 'special_education', 'consultation'):
                await self.layout.navigate(page)
            for journal in (self.layout.counseling_view, self.layout.group_view,
                            self.layout.special_education_view, self.layout.consultation_view):
                self.assertIs(journal.transcripts, self.view)
            self.assertIsNone(self.view.details)
            await self.first_list()
            await self.layout.navigate('home')
            await self.layout.navigate('transcripts')
            self.assertEqual(len(self.list_timers()), 1)
            self.overview.assert_called_once()

    async def test_saved_from_journal_preserves_details_and_returns_to_record(self):
        group = GroupCounselingRepository(self.db).save(GroupCounselingInput(name='가상 집단'))
        key, *_ = self.view.repo.link(Transcript('test.wav', {}, [], title='가상 축어록'),
                                      '집단상담', group.id, None, title='가상 일지')
        _, owner, _ = self.view.repo.linked_journal(key)
        with self.client.content:
            await self.journal_click(owner, '저장된 축어록')
            self.assertEqual(self.layout.active_page, 'transcripts')
            self.assertEqual(self.view.draft.id, key)
            self.assertIn(self.view.review, self.view.details.descendants())
            await self.first_list()
            self.assertEqual([r['id'] for r in self.view.table.rows], [key])
            await self.view.go_to_journal()
            self.assertEqual(self.layout.active_page, 'groups')
            self.close_editor.assert_awaited_once()
            self.layout.group_view.select_group.assert_awaited_once_with(group.id)
            self.layout.group_view.open_editor.assert_awaited_once_with(log=True, log_id=owner)

    async def test_new_from_journal_save_link_return_and_delete(self):
        group = GroupCounselingRepository(self.db).save(GroupCounselingInput(name='가상 집단'))
        with self.client.content:
            await self.journal_click(None, '녹음에서 축어록 만들기')
            self.assertTrue(self.view.dialog.value)
            await self.finish_conversion()
            key = self.view.draft.id
            self.assertIsNotNone(key)
            selection = dict(kind='집단상담', subject=group.id, journal=None, title='새 일지')
            with patch('maeumnarae.views.journals.transcript_view.choose_journal_link', return_value=selection):
                await self.view.link_journal()
            await self.view.go_to_journal()
            self.close_editor.assert_awaited_once()
            self.layout.group_view.open_editor.assert_awaited_once()
            self.assertIn(self.view.review_card, self.view.details.descendants())
            self.assertIsNone(self.view.table)
            await self.first_list()
            self.assertEqual([r['id'] for r in self.view.table.rows], [key])

            def confirm_delete():
                dialog = next(e for e in self.client.elements.values() if isinstance(e, ui.dialog) and e.value)
                dialog.submit(True)

            with patch.object(ui, 'notify'):
                asyncio.get_running_loop().call_soon(confirm_delete)
                await asyncio.wait_for(self.view.delete_transcript(SimpleNamespace(args=key)), 2)
            self.assertEqual(self.view.table.rows, [])
            self.assertIsNone(self.view.draft)
            self.assertEqual(self.overview.call_count, 2)

    async def test_new_save_refreshes_existing_list(self):
        with self.client.content:
            await self.first_list()
            self.assertEqual(self.view.table.rows, [])
            await self.view.open(inline=True)
            await self.finish_conversion()
            self.assertEqual([r['id'] for r in self.view.table.rows], [self.view.draft.id])
            self.assertEqual(self.overview.call_count, 2)

    async def test_lock_and_client_delete_before_initialization(self):
        await self.layout.lock_database()
        self.layout.on_lock.assert_awaited_once()
        await self.layout.navigate('transcripts')
        self.client.delete()
        await asyncio.sleep(0)
        self.assertIsNone(self.view.details)
        self.assertIsNone(self.view.table)
        self.overview.assert_not_called()

    async def test_lock_discards_late_initial_save_result(self):
        async def lock_after_write(func, *args):
            result = func(*args)
            await self.layout.lock_database()
            return result

        with self.client.content, patch('nicegui.run.io_bound', lock_after_write):
            await self.view.open()
            await self.finish_conversion()
        self.layout.on_lock.assert_awaited_once()
        self.assertIsNone(self.view.draft)
        self.assertIsNone(self.view.saved_state)
        self.assertIsNone(self.view.dialog)
        self.overview.assert_not_called()

    async def test_lock_waits_for_save_before_first_list(self):
        with self.client.content:
            await self.view.open()
            self.view.draft = Transcript('test.wav', {}, [], title='저장 중')
            started, release = asyncio.Event(), asyncio.Event()

            async def slow_save(func, *args):
                started.set()
                await release.wait()
                return func(*args)

            with patch('nicegui.run.io_bound', slow_save):
                self.view.schedule_save()
                save = self.view.save_task
                await asyncio.wait_for(started.wait(), 2)
                locking = asyncio.create_task(self.layout.lock_database())
                await asyncio.sleep(0)
                self.layout.on_lock.assert_not_awaited()
                release.set()
                await asyncio.gather(save, locking)
        self.layout.on_lock.assert_awaited_once()
        with self.db.session() as connection:
            self.assertEqual([row[0] for row in connection.execute('SELECT title FROM transcripts')], ['저장 중'])
        self.assertIsNone(self.view.draft)
        self.assertIsNone(self.view.save_task)
        self.overview.assert_not_called()


def segment(text, speaker='1', start=5, end=7):
    return dict(speaker=speaker, text=text, start=start, end=end, overlap=False)


class TranscriptEditingTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        db = Database('synthetic', folder / 'transcripts.db')
        db.initialize()
        self.addCleanup(db.lock)
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.enterContext(patch.object(ui, 'run_javascript'))
        self.client = Client(ui.page('/test-transcript-editing'))
        self.view = app_layout.TranscriptView(db, None, None)

    async def asyncTearDown(self):
        if self.view.save_task:
            await self.view.save_task
        self.client.delete()
        await asyncio.sleep(0)

    async def open_transcript(self, *rows, audio=b''):
        roles = {'1': '상담자', '2': '내담자1'} if rows else {}
        key = self.view.repo.save(None, None, Transcript('synthetic.wav', roles, list(rows), audio))
        with self.client.content:
            await self.view.open(key=key, inline=True)
        return key

    def blocks(self):
        return [e for e in self.view.review.descendants() if 'transcript-message-block' in e.classes]

    def emit(self, element, event, data=None):
        listener, = (e for e in element._event_listeners.values() if e.type == event)
        self.client.handle_event(dict(id=element.id, listener_id=listener.id, args=[json.dumps(data)]))

    def scroll(self, index, *, heights=None):
        container, = (e for e in self.view.review.descendants() if 'transcript-messages' in e.classes)
        self.emit(container, 'vnodeMounted', dict(top=index * ESTIMATED_HEIGHT, bottom=(index + 5) * ESTIMATED_HEIGHT,
                                                 heights=heights or {}, count=len(self.view.draft.segments)))

    def press(self, element):
        UserInteraction(SimpleNamespace(client=self.client), {element}, '').click()

    def click(self, container, label):
        bubble, = (e for e in container.descendants() if isinstance(e, ui.chat_message))
        self.emit(bubble, 'contextmenu')
        item, = (e for e in self.view.review.descendants() if isinstance(e, ui.menu_item)
                 and any(child.text == label for child in e))
        self.press(item)

    def add(self, container):
        button, = (e for e in container.descendants() if 'transcript-insert' in e.classes)
        self.assertTrue(button.visible)
        self.press(button)

    async def test_editor_switch_and_finish(self):
        key = await self.open_transcript(segment('동일'), segment('동일'))
        left, right = self.blocks()
        first, second = [e for e in self.view.review.descendants() if e.props.get('aria-label') == '발화 내용 편집']
        self.press(first)
        old, = (e for e in left.descendants() if isinstance(e, ui.textarea))
        old.set_value('첫 수정')
        late_blur, = (e.handler for e in old._event_listeners.values() if e.type == 'blur')
        late_input, = old._change_handlers
        self.press(second)
        current, = (e for e in right.descendants() if isinstance(e, ui.textarea))
        self.assertTrue(old.is_deleted)
        self.assertEqual(first.text, '첫 수정')
        self.assertNotIn('invisible', first.classes)
        late_blur()
        late_input(SimpleNamespace(sender=old, value='지연된 입력'))
        self.assertFalse(current.is_deleted)
        current.set_value('둘째 수정')
        self.emit(current, 'keydown.escape.stop')
        self.assertTrue(current.is_deleted)
        self.assertEqual(second.text, '둘째 수정')
        self.emit(first, 'keydown.enter.stop.prevent')
        reopened, = (e for e in left.descendants() if isinstance(e, ui.textarea))
        self.assertEqual(reopened.value, '첫 수정')
        self.emit(reopened, 'blur')
        self.assertFalse(any(isinstance(e, ui.textarea) for e in self.view.review.descendants()))
        await self.view.save_task
        self.assertEqual(self.view.repo.load(None, key).segments, [segment('첫 수정'), segment('둘째 수정')])

    async def test_shared_speaker_menu_and_playback(self):
        player = Mock()
        with patch.object(self.view, 'audio_player', return_value=player):
            key = await self.open_transcript(segment('가'), segment('나', '2', 10.75, 12), audio=b'synthetic')
        left, right = self.blocks()
        first, second = [e for e in self.view.review.descendants() if e.props.get('icon') == 'record_voice_over']
        menu, = (e for e in self.view.review.descendants() if isinstance(e, ui.menu))
        self.press(first)
        old, = (e for e in menu.descendants() if isinstance(e, ui.select))
        late_change, = old._change_handlers
        self.assertEqual(old.value, '1')
        self.press(second)
        selector, = (e for e in menu.descendants() if isinstance(e, ui.select))
        self.assertEqual(menu.props['target'], f'#{second.html_id}')
        self.assertEqual(selector.value, '2')
        self.assertTrue(old.is_deleted)
        late_change(SimpleNamespace(sender=old, value='2'))
        self.assertFalse(self.view.has_unsaved_changes())
        selector.set_value('1')
        bubble, = (e for e in right.descendants() if isinstance(e, ui.chat_message))
        self.assertTrue(bubble.props['sent'])
        self.assertFalse(menu.value)
        self.click(left, '위에 말풍선 추가')
        self.click(left, '말풍선 삭제')
        play, = (e for e in right.descendants() if e.props.get('icon') == 'play_arrow')
        self.assertEqual(play.text, '00:00:10')
        self.press(play)
        player.seek.assert_called_once_with(10.75)
        player.play.assert_called_once_with()
        await self.view.save_task
        self.assertEqual(self.view.repo.load(None, key).segments,
                         [segment('', start=5, end=5), segment('나', '1', 10.75, 12)])

    async def test_only_messages_scroll_below_speaker_roles(self):
        await self.open_transcript(*(segment(str(i)) for i in range(100)), audio=b'synthetic')
        self.addCleanup(self.view.close)
        review = self.view.review
        scroller, = (e for e in review.descendants() if 'transcript-content-scroll' in e.classes)
        self.assertIn('overflow-y-auto', scroller.classes)
        messages, = (e for e in scroller if 'transcript-messages' in e.classes)
        player, = (e for e in review if isinstance(e, ui.audio))
        roles, = (e for e in review if any(getattr(child, 'text', '') == '화자 역할' for child in e))
        self.scroll(95)
        self.assertIn(self.blocks()[-1], messages)
        self.assertIn(player, review)
        self.assertIn(roles, review)

    async def test_initial_window_shares_menus_without_editors(self):
        for count in (10, 100, 500):
            with self.subTest(count=count):
                client = Client(ui.page(f'/test-transcript-{count}'))
                self.addCleanup(client.delete)
                with client.content:
                    view = app_layout.TranscriptView(None, None, None)
                    view.review = ui.column()
                    rows = [segment(str(i), str(1 + i % 2), i, i + 1) for i in range(count)]
                    view.draft = Transcript('synthetic.wav', {'1': '상담자', '2': '내담자1'}, rows)
                    before = len(client.elements)
                    view.render()
                    added = len(client.elements) - before
                    visible = min(count, INITIAL_ROWS)
                    self.assertLessEqual(added, 22 + 10 * visible)
                    self.assertEqual(len(view.draft.segments), count)
                    for kind, expected in [(ui.chat_message, visible), (ui.textarea, 0), (ui.context_menu, 1),
                                           (ui.menu, 1), (ui.select, 0)]:
                        self.assertEqual(sum(isinstance(e, kind) for e in client.elements.values()), expected)

    async def test_scroll_to_end_releases_blocks_and_keeps_full_export(self):
        rows = [segment(str(i), str(1 + i % 2), i, i + 1) for i in range(500)]
        key = await self.open_transcript(*rows)
        initial = len(self.client.elements)
        first = self.blocks()[0]
        label, = (e for e in first.descendants() if e.props.get('aria-label') == '발화 내용 편집')
        self.press(label)
        editor, = (e for e in first.descendants() if isinstance(e, ui.textarea))
        editor.set_value('첫 수정')
        for index in range(0, 500, 5):
            self.scroll(index)
            blocks = self.blocks()
            self.assertLessEqual(len(self.client.elements), initial + 1)
            self.assertLessEqual(len(blocks), 5 + 2 * OVERSCAN)
            texts = [e.text for block in blocks for e in block.descendants()
                     if e.props.get('aria-label') == '발화 내용 편집']
            self.assertEqual(texts, [r['text'] for r in self.view.draft.segments[
                max(0, index - OVERSCAN):index + 5 + OVERSCAN]])
        self.assertTrue(first.is_deleted and editor.is_deleted)
        last = self.blocks()[-1]
        speaker, = (e for e in last.descendants() if e.props.get('icon') == 'record_voice_over')
        self.press(speaker)
        selector, = (e for e in self.view.review.descendants() if isinstance(e, ui.select))
        selector.set_value('1')
        self.scroll(0)
        self.assertTrue(selector.is_deleted)
        self.assertEqual(self.view.draft.segments[0]['text'], '첫 수정')
        self.scroll(495)
        bubble, = (e for e in self.blocks()[-1].descendants() if isinstance(e, ui.chat_message))
        self.assertTrue(bubble.props['sent'])
        await self.view.save_task
        with self.client.content:
            await self.view.open(key=key, inline=True)
        rows[0]['text'] = '첫 수정'
        rows[-1]['speaker'] = '1'
        self.assertEqual(self.view.draft.segments, rows)
        expected = '\n'.join(f'[00:{i // 60:02}:{i % 60:02}] {self.view.draft.roles[row["speaker"]]}: {row["text"]}'
                             for i, row in enumerate(rows))
        with patch.object(ui, 'download') as download:
            await self.view.export(SimpleNamespace(args=key))
            download.assert_called_once_with(expected.encode('utf-8'), 'synthetic-축어록.txt')
        self.assertEqual(self.view.repo.export_text(key)[1], expected)

    async def test_insert_and_delete_at_window_edges(self):
        await self.open_transcript(*(segment('동일') for _ in range(80)))
        rows = self.view.draft.segments
        original = list(rows)
        self.scroll(30)
        start = 30 - OVERSCAN
        end = 35 + OVERSCAN
        self.add(self.blocks()[0])
        self.assertEqual(rows[start]['text'], '')
        self.assertIs(rows[start + 1], original[start])
        self.click(self.blocks()[0], '말풍선 삭제')
        self.click(self.blocks()[-1], '아래에 말풍선 추가')
        self.assertIs(rows[end - 1], original[end - 1])
        self.assertEqual(rows[end]['text'], '')
        self.assertIs(rows[end + 1], original[end])
        self.click(self.blocks()[-1], '말풍선 삭제')
        self.assertEqual(list(map(id, rows)), list(map(id, original)))
        self.assertFalse(self.view.has_unsaved_changes())
        self.scroll(75)
        for _ in range(10):
            self.click(self.blocks()[-1], '말풍선 삭제')
        self.assertTrue(self.blocks())
        self.assertEqual(list(map(id, rows)), list(map(id, original[:-10])))

    async def test_long_segment_and_player_survive_window_changes(self):
        player = Mock()
        with patch.object(self.view, 'audio_player', return_value=player) as create_player:
            await self.open_transcript(segment('긴 발화 ' * 1000),
                                       *(segment(str(i), start=i + 0.5, end=i + 1) for i in range(1, 100)),
                                       audio=b'synthetic')
            first = self.blocks()[0]
            self.scroll(12, heights={first.html_id: ESTIMATED_HEIGHT * 20})
            self.assertIs(self.blocks()[0], first)
            self.scroll(114)
            self.assertTrue(first.is_deleted)
            play, = (e for e in self.blocks()[-1].descendants() if e.props.get('icon') == 'play_arrow')
            self.press(play)
            self.scroll(0)
            create_player.assert_called_once_with()
            player.seek.assert_called_once_with(99.5)
            player.play.assert_called_once_with()
            self.assertEqual(self.view.draft.segments[0]['text'], '긴 발화 ' * 1000)

    async def test_identical_segments_with_non_message_sibling(self):
        await self.open_transcript(segment('동일'), segment('동일'))
        rows = self.view.draft.segments
        first, second = rows
        left, right = self.blocks()
        with left.parent_slot.parent:
            ui.separator().move(target_index=0)
        self.click(right, '위에 말풍선 추가')
        self.assertIs(rows[0], first)
        self.assertEqual(rows[1], segment('', start=5, end=5))
        self.assertIs(rows[2], second)
        self.assertEqual(self.blocks()[0], left)
        self.assertEqual(self.blocks()[2], right)
        self.add(right)
        self.assertEqual(rows[2], segment('', start=5, end=5))
        self.assertIs(rows[3], second)
        self.click(right, '말풍선 삭제')
        self.assertEqual(len(rows), 3)
        self.assertIs(rows[0], first)
        self.assertEqual([row['text'] for row in rows], ['동일', '', ''])
        self.assertFalse(left.is_deleted)
        self.assertTrue(right.is_deleted)

    async def test_consecutive_edits_save_and_reopen(self):
        key = await self.open_transcript(segment('가'), segment('나', '2', 10, 12))
        left, right = self.blocks()
        self.click(left, '위에 말풍선 추가')
        self.add(right)
        self.click(right, '아래에 말풍선 추가')
        front, _, middle, _, back = self.blocks()
        rows = self.view.draft.segments
        self.assertEqual(rows, [segment('', start=5, end=5), segment('가'), segment('', start=7, end=7),
                                segment('나', '2', 10, 12), segment('', '2', 12, 12)])
        self.click(front, '말풍선 삭제')
        self.click(middle, '말풍선 삭제')
        self.click(back, '말풍선 삭제')
        self.assertEqual(self.blocks(), [left, right])
        self.assertEqual(rows, [segment('가'), segment('나', '2', 10, 12)])
        self.click(left, '아래에 말풍선 추가')
        editor, = (e for e in self.blocks()[1].descendants() if isinstance(e, ui.textarea))
        editor.set_value('새 발화')
        self.click(left, '말풍선 삭제')
        await self.view.save_task
        self.assertFalse(self.view.has_unsaved_changes())
        with self.client.content:
            await self.view.open(key=key, inline=True)
        self.assertIsNot(self.view.draft.segments, rows)
        self.assertEqual(self.view.draft.segments, [segment('새 발화', start=7, end=7), segment('나', '2', 10, 12)])
        self.assertEqual(self.view.repo.export_text(key),
                         ('synthetic.wav', '[00:00:07] 상담자: 새 발화\n[00:00:10] 내담자1: 나'))
        self.click(self.blocks()[1], '말풍선 삭제')
        self.assertEqual(self.view.draft.segments, [segment('새 발화', start=7, end=7)])

    async def test_empty_list_can_be_refilled(self):
        await self.open_transcript()
        self.assertEqual(self.blocks(), [])
        self.add(self.view.review)
        self.assertEqual(self.view.draft.roles, {'1': '화자 1'})
        self.assertEqual(self.view.draft.segments, [segment('', start=0, end=0)])
        self.click(self.blocks()[0], '말풍선 삭제')
        self.assertEqual(self.view.draft.segments, [])
        self.assertEqual(self.blocks(), [])
        self.add(self.view.review)
        self.assertEqual(self.view.draft.segments, [segment('', start=0, end=0)])


class LazySettingsTest(IsolatedAsyncioTestCase):
    async def test_home_general_and_first_tab_visits(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        licenses = root / 'resources' / 'licenses'
        licenses.mkdir(parents=True)
        (root / 'LICENSE').write_text('가상 라이선스', encoding='utf-8')
        (licenses / 'manifest.json').write_text(
            '{"libraries":[{"name":"example","version":"1","text_file":"notice.txt"},'
            '{"name":"other","text_file":"other.txt"}]}', encoding='utf-8')
        other = licenses / 'other.txt'
        other.write_text('다른 고지문', encoding='utf-8')
        notice = licenses / 'notice.txt'
        notice.write_text('가상 고지문', encoding='utf-8')
        self.enterContext(patch.object(program_info, 'RESOURCE_ROOT', root))
        reads = self.enterContext(patch.object(Path, 'read_text', autospec=True, side_effect=Path.read_text))
        model = next(iter(ai_settings_view.MODEL_CHOICES))
        selected = self.enterContext(patch.object(ai_settings_view, 'selected_model', return_value=model))
        self.enterContext(patch.object(ai_settings_view, 'model_directory', return_value=root))
        installed = self.enterContext(patch.object(ai_settings_view, 'installed_models', return_value={model: True}))
        for name in ('HomeView', 'TranscriptView', 'AutoLock', 'CalendarWindow', 'AutomaticBackupMonitor'):
            self.enterContext(patch.object(app_layout, name))
        school, password, database, export = [
            self.enterContext(patch.object(settings_view, name)) for name in
            ('build_school_settings', 'build_password_settings', 'build_database_settings', 'build_export_settings')
        ]
        client = Client(ui.page('/test-lazy-settings'))
        self.addCleanup(client.delete)
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        timer = self.enterContext(patch('nicegui.ui.timer'))

        def notice_reads():
            files = {notice.resolve(), other.resolve()}
            return [call.args[0] for call in reads.call_args_list if call.args[0] in files]

        def check_unopened():
            self.assertEqual(notice_reads(), [])
            selected.assert_not_called()
            installed.assert_not_called()
            self.assertFalse(any(call.args[1].__name__ == 'check_installation' for call in timer.call_args_list))

        with client.content:
            layout = app_layout.AppLayout(Mock(database=Mock(is_locked=False)), Mock(), Mock(), display=Mock())
            layout.clear_transcripts = Mock()
            layout.build(ui.column(), ui.column(), ui.column())
            self.assertIsNone(layout.refresh_settings)
            self.assertFalse(list(layout.panels['settings'].descendants()))
            school.assert_not_called()
            check_unopened()
            await layout.navigate('settings')
            await layout.refresh_settings()
            tabs = next(e for e in layout.panels['settings'].descendants() if isinstance(e, ui.tabs))
            self.assertEqual(tabs.value, 'general')
            school.assert_called_once()
            for build in (layout.display.build_controls, layout.auto_lock.build_controls, password, database, export):
                build.assert_not_called()
            check_unopened()
            timer.reset_mock()

            async def visit(name):
                tabs.value = name
                await asyncio.sleep(0)

            await visit('about')
            expansions = {e.text: e for e in layout.panels['settings'].descendants()
                          if isinstance(e, ui.expansion)}
            expansions['라이브러리'].open()
            self.assertEqual(notice_reads(), [])
            item = expansions['example 1']
            self.assertFalse(list(item.descendants()))
            item.open()
            self.assertEqual(notice_reads(), [notice.resolve()])
            children = list(item.descendants())
            self.assertEqual([e.text for e in children if isinstance(e, ui.label)], ['가상 고지문'])
            item.close().open()
            self.assertEqual(list(item.descendants()), children)
            selected.assert_not_called()
            installed.assert_not_called()
            timer.assert_not_called()
            await visit('ai')
            selected.assert_not_called()
            timer.assert_called_once()
            self.assertTrue(timer.call_args.kwargs['once'])
            await timer.call_args.args[1]()
            await asyncio.sleep(0)  # 설치 상태 반영을 위한 models.refresh() 완료
            installed.assert_called_once_with(root)
            selected.assert_called_once_with({model: True})
            await visit('display')
            password.assert_not_called()
            await visit('system')
            database.assert_not_called()
            await visit('db')
            controls = [e.id for e in layout.panels['settings'].descendants()]
            await layout.navigate('home')
            await layout.navigate('settings')
            await asyncio.sleep(0)
            self.assertEqual(tabs.value, 'db')
            for name in ('general', 'about', 'ai', 'system', 'display', 'db'):
                await visit(name)
            for build in (school, layout.display.build_controls, layout.auto_lock.build_controls, password, database):
                build.assert_called_once()
            export.assert_not_called()
            self.assertEqual([e.id for e in layout.panels['settings'].descendants()], controls)
            self.assertEqual(notice_reads(), [notice.resolve()])
            selected.assert_called_once()
            installed.assert_called_once_with(root)
            timer.assert_called_once()


class SettingsNavigationTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = Client(ui.page('/test-settings-navigation'))
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.timer = self.enterContext(patch('nicegui.ui.timer'))
        for name in ('HomeView', 'TranscriptView', 'CalendarWindow'):
            self.enterContext(patch.object(app_layout, name))
        self.db = Mock(is_locked=False)
        self.header = Mock()
        self.layout = app_layout.AppLayout(Mock(database=self.db), Mock(), Mock(), display=Mock(),
                                           on_lock=AsyncMock(), counselor_name='가상 교사', on_header_change=self.header)
        self.layout.transcripts.save_task = None
        self.layout.school.get = Mock(return_value=SchoolSettings(counselor_name='가상 교사'))
        self.query = self.enterContext(patch.object(JournalExportRepository, 'school_years', return_value=[2025, 2024]))
        with self.client.content:
            self.layout.build(ui.column(), ui.column(), ui.column())

    async def test_navigation_checks_both_journal_tabs_once(self):
        layout = self.layout
        with self.client.content, patch.object(app_layout, 'confirm_discard', return_value=False) as confirm:
            await layout.navigate('counseling')
            logs, tests = layout.counseling_view, layout.psychological_test_view
            logs.editor_fields = {'title': ui.input(value='수정')}
            logs.editor_original = {'title': '원본'}
            tests.editor_attachments = SimpleNamespace(pending=True)
            await layout.navigate('counseling')
            confirm.assert_not_awaited()
            await layout.open_search_page('검색', ['students'])
            confirm.assert_awaited_once()
            self.assertEqual(layout.active_page, 'counseling')
            self.assertFalse(layout.search_page.active)
            self.assertEqual(logs.editor_fields['title'].value, '수정')
            self.assertTrue(tests.editor_attachments.pending)
            confirm.return_value = True
            self.assertTrue(await layout.navigate('home'))
            self.assertEqual(layout.active_page, 'home')
            self.assertFalse(logs.editor_open)
            self.assertFalse(tests.editor_open)
            await layout.navigate('counseling')
            await layout.navigate('home')
            self.assertEqual(confirm.await_count, 2)

    async def test_event_navigation_ignores_reverted_changes_and_blocks_duplicate_requests(self):
        layout = self.layout
        with self.client.content, patch.object(app_layout, 'confirm_discard') as confirm:
            await layout.navigate('education_events')
            view = layout.education_event_view
            title = ui.input(value='원본')
            view.editor_fields = {'title': title}
            view.editor_original = view.editor_values()
            title.value = '수정'
            title.value = '원본'
            self.assertTrue(await layout.navigate('home'))
            confirm.assert_not_awaited()
            await layout.navigate('education_events')
            title.value = '수정'
            async def decide():
                self.assertFalse(await layout.navigate('search'))
                return True
            confirm.side_effect = decide
            self.assertTrue(await layout.navigate('home'))
            confirm.assert_awaited_once()
            self.assertFalse(view.editor_open)
            self.assertIsNone(view.selected)

    async def test_search_page_from_quick_search(self):
        search = self.layout.search
        search.store.read.return_value = {'global_search_scopes': ['students', 'individual']}
        with self.client.content:
            search.open()
            self.assertTrue(search.dialog.value)
            self.assertNotIn('search', self.layout.buttons)
            await search.show_page('가람')
            self.assertFalse(search.dialog.value)
            self.assertEqual(self.layout.active_page, 'search')
            page = self.layout.search_page
            self.assertEqual(page.query.value, '가람')
            regions = [element for element in self.layout.panels['search'].descendants()
                       if element.props.get('role') == 'region']
            filters, results = regions
            self.assertIn(page.field, filters.descendants())
            self.assertIn(page.results, results.descendants())
            self.assertIs(filters.parent_slot, results.parent_slot)
            self.assertEqual(page.selected_scopes(), ['students', 'individual'])
            with patch.object(page, 'read_page', return_value=([], 0)) as read:
                await page.lookup()
                read.assert_called_once_with('가람', ['students', 'individual'], 0,
                                             dict(field='all', phrase=False, exclude=''))
            search.open()
            await search.show_page('')
            self.assertEqual(page.query.value, '')
            await self.layout.navigate('home')
            self.assertFalse(page.active)
            self.assertFalse(list(self.layout.panels['search'].descendants()))

    async def open_settings(self):
        self.timer.reset_mock()
        await self.layout.navigate('settings')
        self.timer.assert_called_once()
        self.load = self.timer.call_args.args[1]
        self.tabs = next(e for e in self.client.elements.values() if isinstance(e, ui.tabs))
        self.name = next(e for e in self.client.elements.values() if isinstance(e, ui.input) and e.label == '상담교사 이름')

    async def test_home_monitors_and_unsaved_inputs_survive_reentry(self):
        layout = self.layout
        layout.home_view.build.assert_called_once_with('가상 교사')
        layout.school.get.assert_not_called()
        self.query.assert_not_called()
        self.assertCountEqual([call.args[1] for call in self.timer.call_args_list],
                              [layout.auto_lock.tick, layout.prepare_calendar, layout.refresh_students,
                               layout.automatic_backup.check])
        with patch('maeumnarae.views.shell.automatic_backup.run_automatic_backup', return_value={'status': 'ok'}) as backup:
            await layout.automatic_backup.check()
            backup.assert_called_once_with(self.db)
        await self.open_settings()
        await self.load()
        self.assertEqual(self.name.value, '가상 교사')
        self.name.value = '미저장 이름'
        self.tabs.value = 'export'
        await asyncio.sleep(0)
        self.query.assert_called_once()
        years = [e for e in self.client.elements.values() if isinstance(e, ui.select) and e.label == '학년도']
        self.assertEqual(len(years), 3)
        years[0].value = 2024
        await layout.navigate('settings')
        await asyncio.sleep(0)
        self.query.assert_called_once()
        await layout.navigate('home')
        await layout.navigate('settings')
        await asyncio.sleep(0)
        self.assertEqual(self.tabs.value, 'export')
        self.assertEqual(self.query.call_count, 2)
        self.assertEqual(years[0].value, 2024)
        self.tabs.value = 'general'
        await layout.navigate('home')
        await layout.navigate('settings')
        await asyncio.sleep(0)
        self.assertEqual(self.query.call_count, 2)
        self.assertEqual(self.name.value, '미저장 이름')
        self.assertFalse(self.name.is_deleted)
        layout.school.get.assert_called_once()
        self.timer.assert_called_once()
        self.header.assert_not_called()
        layout.home_view.set_counselor_name.assert_not_called()

    async def test_only_visible_export_refreshes(self):
        await self.open_settings()
        self.tabs.value = 'export'
        await self.layout.navigate('home')
        await asyncio.sleep(0)
        self.query.assert_not_called()
        await self.layout.navigate('settings')
        self.tabs.value = 'general'
        self.tabs.value = 'export'
        await asyncio.sleep(0)
        self.query.assert_called_once()

    async def test_reentry_during_export_ignores_previous_result(self):
        await self.open_settings()
        first, second = asyncio.Future(), asyncio.Future()

        async def delayed(fn):
            return await fn()

        with patch('nicegui.run.io_bound', delayed):
            self.query.side_effect = [first, second]
            self.tabs.value = 'export'
            await asyncio.sleep(0)
            await self.layout.navigate('home')
            await self.layout.navigate('settings')
            first.set_result([2023])
            await asyncio.sleep(0)
            years = [e for e in self.client.elements.values() if isinstance(e, ui.select) and e.label == '학년도']
            self.assertEqual([field.value for field in years], [None] * 3)
            second.set_result([2025])
            await asyncio.sleep(0)
            self.assertEqual(self.query.call_count, 2)
            self.assertEqual([field.value for field in years], [2025] * 3)

    async def test_late_school_save_cannot_update_header_after_database_lock(self):
        await self.open_settings()
        await self.load()
        save = next(e for e in self.client.elements.values() if isinstance(e, ui.button) and e.text == '학교 정보 저장')
        response = asyncio.Future()
        with patch('nicegui.run.io_bound', new=lambda *_: response), patch('nicegui.ui.notify') as notify:
            UserInteraction(SimpleNamespace(client=self.client), {save}, '학교 정보 저장').click()
            await asyncio.sleep(0)
            self.assertFalse(save.enabled)
            self.db.is_locked = True
            response.set_result(SchoolSettings(counselor_name='늦은 응답'))
            await asyncio.sleep(0)
            self.assertEqual(self.name.value, '가상 교사')
            self.layout.home_view.set_counselor_name.assert_not_called()
            self.header.assert_not_called()
            notify.assert_not_called()

    async def test_auto_lock_discards_pending_school_and_export_results(self):
        await self.open_settings()
        release = asyncio.Event()

        async def delayed(func, *args):
            result = func(*args)
            await release.wait()
            return result

        with patch('nicegui.run.io_bound', delayed), patch.object(JournalExportView, 'apply_school_years') as apply:
            load = asyncio.create_task(self.load())
            self.tabs.value = 'export'
            await asyncio.sleep(0)
            self.layout.school.get.assert_called_once()
            self.query.assert_called_once()
            self.layout.auto_lock.last_activity = 0
            await self.layout.auto_lock.tick()
            self.layout.on_lock.assert_awaited_once()
            self.assertTrue(self.layout.automatic_backup.stopped)
            release.set()
            await load
            await asyncio.sleep(0)
            self.assertFalse(self.name.value)
            apply.assert_not_called()
            self.header.assert_not_called()


class ExportSettingsTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Client(ui.page('/test-export-settings'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.timer = self.enterContext(patch('nicegui.ui.timer'))
        self.current = current_school_year()

    def build(self, db):
        self.forms = []

        def create_form(*args, **kwargs):
            form = JournalExportView(*args, **kwargs)
            self.forms.append(form)
            return form

        for name in ('build_ai_settings', 'build_password_settings', 'build_database_settings', 'build_about'):
            self.enterContext(patch.object(settings_view, name))
        self.enterContext(patch.object(export_settings_view, 'JournalExportView', create_form))
        with self.client.content:
            self.refresh = settings_view.build_settings(display=Mock(), database=db)
        self.tabs = next(e for e in self.client.elements.values() if isinstance(e, ui.tabs))
        self.assertFalse(self.forms)

    async def enter_export(self):
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.tabs.value = 'export'
        await asyncio.sleep(0)
        self.years = [e for e in self.client.elements.values() if isinstance(e, ui.select) and e.label == '학년도']
        self.assertEqual(len(self.years), 3)

    async def open_forms(self, years, today):
        self.query = self.enterContext(patch.object(JournalExportRepository, 'school_years', return_value=years))
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'forms.db')
        db.initialize()
        self.build(db)

        def pdf_inputs(**kwargs):
            fields = journal_period_inputs.journal_period_inputs(**kwargs)
            self.pdf_period, _, self.pdf_start, self.pdf_end, self.pdf_status = fields
            return fields

        with (patch.object(journal_period_inputs, 'today_kst', return_value=today),
              patch.object(journal_print_view, 'journal_period_inputs', pdf_inputs)):
            await self.enter_export()
        self.pdf_button = next(e for e in self.client.elements.values()
                               if isinstance(e, ui.button) and e.text == '모든 일지 PDF 내보내기')

    async def click_pdf(self):
        UserInteraction(SimpleNamespace(client=self.client), {self.pdf_button}, self.pdf_button.text).click()
        await asyncio.sleep(0)

    async def test_school_year_bounds_and_independent_status(self):
        await self.open_forms([2025, 2024, 2023], date(2024, 2, 29))
        journals, ledger = self.forms
        self.assertEqual((journals.start.value, journals.end.value), ('2023-03-01', '2024-02-29'))
        journals.year.value, ledger.year.value, self.years[2].value = 2023, 2024, 2025
        ledger.status.value = 'completed_scheduled'
        self.pdf_status.value = 'completed_scheduled'
        await self.refresh()
        self.assertEqual([field.value for field in self.years], [2023, 2024, 2025])
        result = SimpleNamespace(count=0, counts={}, issues=(), student_count=0)
        for form, name, first, last, status in (
            (journals, 'export_journals', date(2023, 3, 1), date(2024, 2, 29), 'completed'),
            (ledger, 'export_ledger', date(2024, 3, 1), date(2025, 2, 28), 'completed_scheduled'),
        ):
            with patch.object(journal_export_view, name, return_value=result) as export:
                await form.generate()
                options = export.call_args.args[1]
                self.assertEqual((options.start, options.end, options.status), (first, last, status))
        with patch.object(journal_print_view, 'print_dialog') as dialog:
            await self.click_pdf()
            request = dialog.await_args.args[1]
            self.assertEqual(request.bounds, (date(2025, 3, 1), date(2026, 3, 1)))
            self.assertEqual(request.statuses, ('completed', 'scheduled'))

    async def test_custom_period_without_years_and_validation(self):
        await self.open_forms([], date(2024, 3, 1))
        journals, ledger = self.forms
        self.assertFalse(any(button.enabled for button in (journals.prepare, ledger.prepare, self.pdf_button)))
        journals.period.value = 'custom'
        self.assertTrue(journals.start.visible and journals.end.enabled and journals.prepare.enabled)
        self.assertFalse(journals.year.visible or ledger.prepare.enabled or self.pdf_button.enabled)
        self.assertEqual((journals.start.value, journals.end.value), ('2024-03-01', '2024-03-01'))
        journals.start.value = '2024-03-02'
        await journals.generate()
        self.assertEqual(journals.message.text, '내보낼 기간과 선택 항목을 확인해 주세요.')
        self.pdf_period.value = 'custom'
        self.assertTrue(self.pdf_button.enabled)
        self.pdf_start.value = '2024-03-03'
        with patch('nicegui.ui.notify') as notify:
            await self.click_pdf()
            notify.assert_called_once_with('학년도 또는 시작일·종료일을 확인해 주세요. 시작일은 종료일보다 늦을 수 없습니다.', type='warning')
        self.assertEqual(journals.message.text, '내보낼 기간과 선택 항목을 확인해 주세요.')
        self.pdf_end.value = '2024-03-04'
        with patch.object(journal_print_view, 'print_dialog') as dialog:
            await self.click_pdf()
            request = dialog.await_args.args[1]
            self.assertEqual(request.bounds, (date(2024, 3, 3), date(2024, 3, 5)))
            self.assertEqual(request.statuses, ('completed',))
        self.assertEqual(ledger.message.text, '내보낼 일지 기록이 없습니다.')
        journals.period.value = self.pdf_period.value = 'year'
        self.assertFalse(journals.start.enabled or journals.end.visible or journals.prepare.enabled or self.pdf_button.enabled)
        journals.period.value = 'custom'
        self.assertEqual(journals.start.value, '2024-03-02')

    async def test_refresh_while_preparing_downloads(self):
        await self.open_forms([2023], date(2024, 2, 29))
        journals, ledger = self.forms
        release = asyncio.Event()

        async def delayed(func, *args):
            if func is journal_export_view.export_journals:
                await release.wait()
                return SimpleNamespace(count=0, counts={}, issues=(), content=b'test')
            return func(*args)

        async def wait_for_pdf(*args):
            await release.wait()

        with patch('nicegui.run.io_bound', delayed), patch.object(journal_print_view, 'print_dialog', wait_for_pdf):
            task = asyncio.create_task(journals.generate())
            await self.click_pdf()
            self.assertFalse(self.pdf_button.enabled or any(field.enabled for field in journals.controls))
            self.assertTrue(self.years[2].enabled)
            self.query.reset_mock()
            self.query.return_value = [2024]
            await self.refresh()
            self.query.assert_called_once()
            self.assertEqual([field.value for field in self.years], [2023, 2024, 2023])
            release.set()
            await task
            await asyncio.sleep(0)
        self.assertTrue(journals.download_button.enabled and self.pdf_button.enabled)
        await self.refresh()
        self.assertEqual([field.value for field in self.years], [2024] * 3)
        self.assertFalse(journals.download_button.enabled)

    async def test_first_entry_and_refresh_query_counts(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'export.db')
        db.initialize()
        years = [self.current - i for i in range(3)]
        for year in years:
            EducationEventRepository(db).save(EducationEventInput(title='교육', event_date=date(year, 3, 1)))
        session = db.session
        statements = []

        @contextmanager
        def traced_session():
            with session() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        self.enterContext(patch.object(db, 'session', traced_session))
        calls = self.enterContext(patch.object(JournalExportRepository, 'school_years', autospec=True,
                                               side_effect=JournalExportRepository.school_years))
        self.build(db)
        self.timer.assert_not_called()
        await self.refresh()
        calls.assert_not_called()
        for action in (self.enter_export, self.refresh):
            with self.subTest(action=action.__name__):
                calls.reset_mock()
                statements.clear()
                await action()
                calls.assert_called_once()
                self.assertEqual(sum(sql.lstrip().upper().startswith('SELECT') for sql in statements), 2)
                self.assertEqual([list(field.options) for field in self.years], [years] * 3)
                if action == self.enter_export:
                    for field, value in zip(self.years, years):
                        field.value = value
                self.assertEqual([field.value for field in self.years], years)

    async def test_retry_empty_fallback_and_downloads(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'empty.db')
        db.initialize()
        self.build(db)
        await self.enter_export()
        self.assertTrue(all(field.value is None and not field.enabled for field in self.years))
        self.assertEqual(self.message_count('내보낼 일지 기록이 없습니다.'), 3)
        query = self.enterContext(patch.object(JournalExportRepository, 'school_years'))
        query.side_effect = DatabaseError('오류')
        await self.refresh()
        self.assertEqual(self.message_count('학년도 목록을 불러오지 못했습니다.'), 3)
        query.side_effect = None
        year = self.current
        query.return_value = [year + 1, year, year - 1]
        await self.refresh()
        self.assertEqual(self.message_count('학년도 목록을 불러오지 못했습니다.'), 0)
        self.assertEqual([field.value for field in self.years], [year] * 3)
        journals, ledger = self.forms
        journals.year.value = year - 1
        journals.busy = True
        journals.message.text = '생성 중'
        ledger.year.value = year + 1
        result = Mock()
        ledger.result = result
        ledger.download_button.enable()
        ledger.students_download_button.enable()
        query.return_value = [year + 1, year]
        await self.refresh()
        self.assertEqual(journals.year.value, year - 1)
        self.assertEqual(journals.message.text, '생성 중')
        journals.busy = False
        await self.refresh()
        self.assertEqual([field.value for field in self.years], [year, year + 1, year])
        query.return_value = [year + 1, year - 2]
        await self.refresh()
        self.assertEqual([field.value for field in self.years], [year + 1] * 3)
        self.assertIs(ledger.result, result)
        self.assertTrue(ledger.download_button.enabled and ledger.students_download_button.enabled)

    def message_count(self, text):
        return sum(isinstance(e, ui.label) and e.text == text for e in self.client.elements.values())


class JournalListTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Client(ui.page('/test-journal-list'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.ui.timer'))
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        now = datetime.now(timezone.utc)
        self.entry = SimpleNamespace(
            id=7, starts_at=now, status='completed', category='상담', duration_minutes=30,
            counseling_area='학업', consultation_area='진로', title='일지', test_date=now.date(),
            test_time=None, target='학생',
        )

    def make_view(self, kind):
        repo = Mock()
        view = kind(repo, repo) if kind is CounselingView else kind(repo)
        if isinstance(view, CounselingView):
            view.counseling = repo
            repo.list_case_summaries.return_value = [self.entry]
            view.selected_case = SimpleNamespace(id=9, title='교육')
        elif kind is ConsultationView:
            view.consultations = repo
        else:
            view.repository = repo
        with self.client.content:
            view.build()
        view.selected = SimpleNamespace(id=5)
        if kind is GroupCounselingView:
            repo.list_logs = repo.list
            repo.count_logs = repo.count
        repo.count.return_value = PAGE_SIZE + 1
        repo.list.return_value = [self.entry]
        return view, repo

    async def test_group_list_queries_and_selected_members(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'groups.db')
        db.initialize()
        repo = GroupCounselingRepository(db)
        students = StudentRepository(db)
        second = students.create(StudentInput(name='나래', grade=2, classroom='3'))
        first = students.create(StudentInput(name='가람', grade=1, classroom='2', student_number='7'))
        with db.session(write=True) as connection:
            connection.executemany("""INSERT INTO counseling_groups
                (name, facilitator, participants, purpose, notes, created_at, updated_at)
                VALUES (?, '', '', '', '', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
                [(f'집단 {i}',) for i in range(1, 100)])
        group = repo.save(GroupCounselingInput(
            name='봄', facilitator='교사', period='2026-02-28 - 2026-03-01',
            student_ids=[second.id, first.id]))
        view = GroupCounselingView(repo)
        with self.client.content:
            view.build()
        statements = []
        session = db.session

        @contextmanager
        def traced_session():
            with session() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(db, 'session', traced_session):
            await view.load_groups()
        selects = [' '.join(sql.lower().split()) for sql in statements
                   if sql.lstrip().lower().startswith('select')]
        self.assertEqual(len(selects), 1)
        self.assertNotIn('group_counseling_members', selects[0])
        self.assertTrue(selects[0].startswith('select id, name, facilitator, period from counseling_groups '))
        self.assertEqual([row['id'] for row in view.table.rows], list(range(100, 0, -1)))
        self.assertEqual(view.table.rows[0], dict(id=group.id, school_year=2025, name='봄', facilitator='교사'))
        self.assertEqual(view.table.rows[1], dict(id=99, school_year='미입력', name='집단 99', facilitator='미입력'))
        self.assertEqual([g.id for g in repo.list_summaries(limit=2, offset=1)], [99, 98])
        await view.select_group(group.id)
        self.assertEqual(view.selected.student_ids, [first.id, second.id])
        self.assertEqual([chip.text for chip in view.details.descendants() if isinstance(chip, ui.chip)],
                         ['가람 · 1학년 2반 · 번호 7', '나래 · 2학년 3반 · 번호 미입력'])
        self.assertEqual(repo.list(limit=1), [view.selected])

    async def test_psychological_test_editor_has_draft_action(self):
        self.enterContext(patch('nicegui.ui.run_javascript'))
        view, _ = self.make_view(PsychologicalTestView)
        view.selected.name = '가람'
        self.entry.student_id = view.selected.id
        self.entry.content = '검사 결과'
        self.entry.content_format = 'text'
        hint = '새 심리검사 일지를 작성하거나 일지를 선택해 주세요.'

        def editor_labels():
            return [e.text for e in view.editor_container.descendants() if isinstance(e, ui.label)]

        self.assertIn(hint, editor_labels())
        with patch('maeumnarae.views.journals.psychological_test_view.default_duration_minutes', return_value=60):
            for entry in (None, self.entry):
                await view.open_editor(entry)
                self.assertNotIn(hint, editor_labels())
                self.assertNotIn('새 심리검사 일지', editor_labels())
                self.assertNotIn('심리검사 일지 수정', editor_labels())
                self.assertNotIn(view.selected.name, editor_labels())
                editor = next(e for e in self.client.elements.values() if isinstance(e, ui.editor))
                self.assertIn('draft', editor.slots)
                self.assertEqual(view.editor_attachments.repository.record_id, entry.id if entry else None)
        view.clear_editor()
        self.assertIn(hint, editor_labels())

    async def test_views_page_and_refresh(self):
        for kind in (CounselingView, SpecialEducationView, GroupCounselingView,
                     ConsultationView, PsychologicalTestView):
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                logs = view.logs
                if kind is PsychologicalTestView:
                    view.journal_selection.select(self.entry.id)
                await view.load_logs()
                args, kwargs = ((), dict(student_id=5, case_id=9)) if isinstance(
                    view, CounselingView) else ((5,), {})
                repo.count.assert_called_once_with(*args, **kwargs)
                if kind is CounselingView:
                    repo.list.assert_not_called()
                    repo.list_case_summaries.assert_called_once_with(**kwargs, limit=PAGE_SIZE, offset=0)
                else:
                    repo.list.assert_called_once_with(*args, **kwargs, limit=PAGE_SIZE, offset=0)
                self.assertFalse(logs.previous.enabled)
                self.assertTrue(logs.next.enabled)
                self.assertIn('1건', logs.message.text)
                await logs.move(1)
                self.assertEqual(logs.page_label.text, '2페이지/2페이지')
                self.assertTrue(logs.previous.enabled)
                self.assertFalse(logs.next.enabled)
                if kind is PsychologicalTestView:
                    self.assertEqual(view.journal_selection.rows[7].props['aria-pressed'], 'true')
                await view.load_logs()  # 저장 후 첫 페이지 갱신
                self.assertEqual(logs.offset, 0)
                await logs.move(1)
                repo.count.return_value = PAGE_SIZE
                await view.after_log_deleted()
                self.assertEqual(logs.page_label.text, '1페이지/1페이지')
                self.assertFalse(logs.next.enabled)
                self.assertFalse(logs.previous.enabled)

    async def test_case_summaries_and_ownership(self):
        folder = self.enterContext(TemporaryDirectory())
        db = Database('test', Path(folder) / 'cases.db')
        db.initialize()
        students = StudentRepository(db)
        first, second = [students.create(StudentInput(name=name, grade=1, classroom='1'))
                         for name in ('가람', '나래')]
        case, other, foreign = [CaseRepository(db).save(CounselingCaseInput(
            student_id=student.id, title=f'사례 {i}')) for i, student in enumerate((first, first, second))]
        repo = CounselingRepository(db)

        def create(owner, day):
            return repo.create(CounselingInput(
                student_id=owner.student_id, case_id=owner.id, title=owner.title,
                starts_at=datetime(2026, 3, day, tzinfo=timezone.utc),
                content_markdown='본문', private_note_html='비밀 메모'))

        a, b, c = create(case, 2), create(case, 1), create(case, 2)
        excluded = [create(other, 3), create(foreign, 3)]
        scope = dict(student_id=first.id, case_id=case.id)
        statements = []
        session = db.session

        @contextmanager
        def traced_session():
            with session() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(db, 'session', traced_session):
            self.assertEqual(repo.count(**scope), 3)
            rows = repo.list_case_summaries(**scope, limit=2)
            rows += repo.list_case_summaries(**scope, limit=2, offset=2)
        selects = [' '.join(sql.lower().split()) for sql in statements
                   if sql.lstrip().lower().startswith('select')]
        self.assertEqual(len(selects), 3)
        for sql in selects:
            self.assertIn(f'where student_id={first.id} and case_id={case.id}', sql)
        for sql in selects[1:]:
            self.assertTrue(sql.startswith(
                'select id, starts_at, duration_minutes, category, status, title, counseling_area from counseling '))
        self.assertEqual([row.id for row in rows], [c.id, a.id, b.id])
        self.assertEqual(repo.list(**scope), [c, a, b])
        mismatch = dict(student_id=second.id, case_id=case.id)
        self.assertEqual(repo.count(**mismatch), 0)
        self.assertEqual(repo.list_case_summaries(**mismatch), [])

        view = CounselingView(students, repo)
        with self.client.content:
            view.build()
        view.selected, view.selected_case = first, case
        with patch('maeumnarae.views.journals.counseling_view.list_print_tools') as pdf:
            await view.load_logs()
            pdf.assert_called_once_with(view, db, 'individual', (first.id, case.id))
            self.assertEqual([call.args[0] for call in pdf.return_value.row.call_args_list],
                             [c.id, a.id, b.id])
        with patch.object(view, 'build_editor') as editor, patch.object(ui, 'notify'):
            for entry in excluded:
                await view.open_editor(entry.id)
            editor.assert_not_called()
        self.assertEqual(repo.get(a.id), a)

    async def test_counseling_requires_student_and_case(self):
        view, repo = self.make_view(CounselingView)
        student = view.selected
        view.selected = None
        await view.load_logs()
        view.selected, view.selected_case = student, None
        await view.load_logs()
        repo.count.assert_not_called()
        repo.list_case_summaries.assert_not_called()
        repo.list.assert_not_called()

    async def test_failed_calendar_lookup_preserves_page(self):
        for kind in (CounselingView, SpecialEducationView):
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                await view.load_logs(PAGE_SIZE)
                cards = list(view.logs.cards)
                repo.get.side_effect = [None, DatabaseError('조회 실패')]
                with patch('nicegui.ui.notify') as notify:
                    for _ in range(2):
                        await view.open_record(99)
                        self.assertEqual(view.logs.offset, PAGE_SIZE)
                        self.assertEqual(view.logs.page_label.text, '2페이지/2페이지')
                        self.assertEqual(list(view.logs.cards), cards)
                        self.assertTrue(view.logs.previous.enabled)
                    self.assertEqual(notify.call_count, 2)

    async def test_delete_last_item_on_third_page(self):
        view, repo = self.make_view(CounselingView)
        repo.count.return_value = 2 * PAGE_SIZE + 1
        await view.load_logs(2 * PAGE_SIZE)
        repo.count.return_value -= 1
        await view.after_log_deleted()
        self.assertEqual(view.logs.offset, PAGE_SIZE)
        self.assertEqual(view.logs.page_label.text, '2페이지/2페이지')

    async def test_error_retry_empty(self):
        view, repo = self.make_view(PsychologicalTestView)
        repo.count.side_effect = [DatabaseError('조회 실패'), 0]
        repo.list.return_value = []
        await view.load_logs()
        logs = view.logs
        self.assertEqual(logs.message.text, '조회 실패')
        self.assertFalse(logs.next.enabled)
        self.enterContext(patch("nicegui.core.loop", asyncio.get_running_loop()))
        retry, = list(logs.cards)
        UserInteraction(SimpleNamespace(client=self.client), {retry}, "다시 시도").click()
        await asyncio.sleep(0)
        self.assertEqual(logs.message.text, '등록된 심리검사 일지가 없습니다.')
        self.assertEqual(logs.page_label.text, '1페이지/1페이지')
        self.assertFalse(logs.previous.enabled or logs.next.enabled)
        self.assertFalse(list(logs.cards))

    async def test_stale_response_and_failure_after_reset(self):
        view, _ = self.make_view(CounselingView)
        for reset in (False, True):
            pending = asyncio.get_running_loop().create_future()

            async def delayed(*args, **kwargs):
                return await pending

            with patch('nicegui.run.io_bound', delayed):
                task = asyncio.create_task(view.load_logs())
                await asyncio.sleep(0)
            self.assertEqual(view.logs.message.text, view.logs.loading)
            self.assertFalse(view.logs.previous.enabled or view.logs.next.enabled)
            if reset:
                await view.select_student(None)
                pending.set_exception(DatabaseError('이전 오류'))
                await task
                self.assertEqual(view.logs.message.text, '')
                self.assertFalse(view.journal_selection.rows)
            else:
                await view.select_case(SimpleNamespace(id=10, student_id=5))
                pending.set_result(([], 0, 1))
                await task
                self.assertIn(7, view.journal_selection.rows)
                self.assertTrue(view.logs.next.enabled)

    async def test_switch_while_loading(self):
        for kind, select in [
            (GroupCounselingView, 'select_group'),
            (ConsultationView, 'select_teacher'),
            (PsychologicalTestView, 'select_student'),
        ]:
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                repo.get.return_value = SimpleNamespace(
                    id=6, name='새 대상', enrollment_label='1반', facilitator='', period='',
                    counseling_area='', purpose='', participant_labels=[], notes='', student_ids=[],
                )
                pending = asyncio.get_running_loop().create_future()

                async def delayed(*args, **kwargs):
                    return await pending

                with patch('nicegui.run.io_bound', delayed):
                    task = asyncio.create_task(view.load_logs(PAGE_SIZE))
                    await asyncio.sleep(0)
                await getattr(view, select)(6)
                pending.set_result(([], PAGE_SIZE, 2))
                await task
                repo.list.assert_called_once_with(6, limit=PAGE_SIZE, offset=0)
                self.assertEqual(view.logs.page_label.text, '1페이지/2페이지')
                self.assertIn('1건', view.logs.message.text)
