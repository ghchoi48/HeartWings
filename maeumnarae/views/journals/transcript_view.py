"""로컬 녹음 변환과 회기별 축어록 검토."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import secrets
import subprocess
import sys
from time import monotonic

from fastapi import Request
from nicegui import app, ui, run

from maeumnarae.views.shared.data_table import data_table
from starlette.responses import Response, StreamingResponse

from maeumnarae.views.shared.scroll_card import scroll_card, shadow_scroll
from maeumnarae.core.dates import KST
from maeumnarae.views.shared.table_selection import bind_current_row
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.repositories.journals.transcript_repo import Transcript, TranscriptRepository, plain_text, timestamp
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.services.transcription import (
    GPU_BACKENDS, GPU_UNAVAILABLE, MAX_AUDIO_BYTES, MODEL_INSTALL_NOTICE,
    selected_acceleration, selected_model,
)
from maeumnarae.views.journals import transcript_autosave
from maeumnarae.views.journals.transcript_link_dialog import choose_journal_link
from maeumnarae.views.journals.transcript_window import TranscriptWindow
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.search_fields import search_input

MIME = {'.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4'}
ROLE_OPTIONS = ['상담자', *(f'내담자{number}' for number in range(1, 12))]
COUNSELOR_ROLES = {'상담자', '상담교사', '상담사'}

# 같은 시점에 발생한 입력값 변경을 Vue가 먼저 전송한 뒤 편집 대상을 전환한다.
AFTER_INPUT = '() => Vue.nextTick(() => emit())'
CLICK_TEXT_OFFSET = '''event => {
    const send = offset => Vue.nextTick(() => emit(offset));
    const label = event.currentTarget;
    const {clientX: x, clientY: y} = event;
    const caret = document.caretPositionFromPoint?.(x, y);
    const range = document.createRange();
    range.selectNodeContents(label);
    if (caret && label.contains(caret.offsetNode)) {
        range.setEnd(caret.offsetNode, caret.offset);
    } else {
        const hit = document.caretRangeFromPoint?.(x, y);
        if (!hit || !label.contains(hit.startContainer)) {
            send(null);
            return;
        }
        range.setEnd(hit.startContainer, hit.startOffset);
    }
    send(range.toString().length);
}'''


def _stream_worker(process, content, events):
    provider = None
    with process:
        with process.stdin:
            process.stdin.write(content)
        for line in process.stdout:
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                # Native GPU diagnostics can share stdout with the worker.
                if provider in GPU_BACKENDS:
                    continue
                raise
            if 'provider' in event:
                provider = event['provider']
            else:
                events.put(event)
    return provider


class TranscriptView:
    def __init__(self, database, show_page, open_journal):
        self.show_page = show_page
        self.open_journal = open_journal
        self.repo = TranscriptRepository(database)
        self.dialog = self.process = self.route = None
        self.source = b''
        self.draft = None
        self.busy = False
        self.generating = False
        self.deleting = False
        self.ticket = 0
        self.panel = self.details = None
        self.table = None
        self.progress_dialog = None
        self.upload_revision = 0
        self.saved_state = None
        self.save_lock = asyncio.Lock()
        self.save_task = None

    def review_state(self, draft):
        return deepcopy((draft.title, draft.roles, draft.segments))

    def has_unsaved_changes(self):
        if self.draft is not None:
            return self.draft.id is None or (self.draft.title, self.draft.roles, self.draft.segments) != self.saved_state
        return bool(self.source)

    def prepare_details(self):
        # 일지에서 먼저 연 검토 화면은 목록으로 이동해도 그대로 유지한다.
        if self.details is not None:
            return
        parent = self.panel if self.panel is not None else ui.context.slot
        with parent, ui.column().classes('w-full gap-5 p-4 md:p-8'):
            ui.label('녹음 축어록').classes('text-3xl font-bold text-slate-800')
            # 목록과 본문이 세로로 쌓여도 고정된 화자 역할 아래에 발화가 보이도록 한다.
            with ui.element('div').classes('w-full grid grid-cols-1 lg:grid-cols-[3fr_7fr] items-start gap-6 '
                                           'max-lg:grid-rows-[minmax(8rem,1fr)_minmax(20rem,1fr)]'):
                self.list_card = scroll_card()
                self.details = ui.card().classes('transcript-content-card w-full min-w-0 rounded-2xl p-0')
                self.show_empty_details()

    def build(self):
        self.prepare_details()
        with self.list_card:
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('축어록 목록').classes('text-xl font-bold')
                ui.button('새 축어록', icon='add', on_click=lambda: self.open(inline=True)).bind_visibility_from(
                    self, 'generating', value=False)
                with ui.button(on_click=self.show_progress).props('aria-label="작업 중: 진행 상황 보기"').bind_visibility_from(self, 'generating'):
                    ui.spinner(size='1em', color='white').classes('q-mr-sm')
                    ui.label('작업 중')
                    ui.tooltip('진행 상황 보기')
            self.table = data_table(columns=[
                dict(name=k, label=v, field=k, align='left', sortable=True)
                for k, v in [('title', '제목'), ('name', '대상'), ('day', '상담일')]
            ] + [dict(name='actions', label='', field='id', align='right')], rows=[], row_key='id', pagination=10).props(
                'no-data-label="저장된 축어록이 없습니다" no-results-label="검색 결과가 없습니다"')
            with self.table.add_slot('top'):
                search_input('축어록 검색').props('outlined dense clearable').classes('w-full').bind_value(self.table, 'filter')
            self.table.on('rowClick', self.select_row, js_handler='(event, row) => emit(row.id)')
            bind_current_row(self.table, self, 'draft')
            self.table.add_slot('body-cell-actions', '''
                <q-td :props="props" class="whitespace-nowrap">
                    <q-btn flat round dense icon="download" aria-label="TXT 내보내기"
                           @click.stop="$parent.$emit('export_transcript', props.row.id)">
                        <q-tooltip>TXT 내보내기</q-tooltip>
                    </q-btn>
                    <q-btn flat round dense color="negative" icon="delete_outline" aria-label="축어록 삭제"
                           @click.stop="$parent.$emit('delete_transcript', props.row.id)">
                        <q-tooltip>축어록 삭제</q-tooltip>
                    </q-btn>
                </q-td>
            ''')
            self.table.on('delete_transcript', self.delete_transcript)
            self.table.on('export_transcript', self.export)
            self.list_status = ui.label().props('role=status')
            ui.timer(0, self.reload, once=True)

    def show_empty_details(self):
        self.details.clear()
        with self.details, ui.column().classes('w-full p-6'):
            ui.label('축어록 내용').classes('text-xl font-bold')
            ui.separator()
            ui.label('왼쪽 목록에서 축어록을 선택해 주세요.').classes('text-slate-500')

    async def reload(self):
        if self.table is None or self.table.is_deleted or self.repo.database.is_locked:
            return
        try:
            rows = await run.io_bound(self.repo.overview)
            if self.repo.database.is_locked or self.table.is_deleted:
                return
            for row in rows:
                row['day'] = datetime.fromisoformat(row['starts_at']).astimezone(KST).strftime('%Y-%m-%d') if row['starts_at'] else ''
            self.table.rows = rows
            self.table.update()
        except DatabaseError as error:
            self.list_status.text = str(error)

    async def select_row(self, event):
        row = next((row for row in self.table.rows if row['id'] == event.args), None)
        if row is None:
            return
        await self.open_row(row)

    async def open_row(self, row):
        if self.draft and self.draft.id == row['id']:
            return
        await self.open(row['counseling_id'], row['created_at'], key=row['id'], inline=True)

    async def delete_transcript(self, event):
        if self.deleting:
            return
        if self.busy:
            ui.notify('진행 중인 작업이 끝난 후 삭제해 주세요.', type='warning')
            return
        row = next((row for row in self.table.rows if row['id'] == event.args), None)
        if row is None:
            return
        self.deleting = True
        dialog = None
        try:
            with ui.dialog().props('persistent') as dialog, ui.card().classes('max-w-lg p-6'):
                ui.label('축어록 삭제').classes('text-xl font-bold')
                ui.label(f'“{row["title"] or row["filename"]}”을(를) 삭제할까요?').classes('break-words')
                ui.label('축어록과 저장된 녹음이 함께 삭제되며, 되돌릴 수 없습니다.')
                if self.draft and self.draft.id == row['id'] and self.has_unsaved_changes():
                    ui.label('현재 편집 중인 내용도 함께 닫힙니다.')
                with ui.row().classes('w-full justify-end'):
                    ui.button('취소', on_click=lambda: dialog.submit(False)).props('flat')
                    ui.button('삭제 확인', on_click=lambda: dialog.submit(True)).props('color=negative')
            if not await dialog:
                return
            async with self.save_lock:
                await run.io_bound(DeletionRepository(self.repo.database).delete, 'transcript', row['id'])
                if self.draft and self.draft.id == row['id']:
                    self.close()
            await self.reload()
            ui.notify('축어록을 삭제했습니다.', type='positive')
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
        finally:
            self.deleting = False
            if dialog is not None and not dialog.is_deleted:
                dialog.delete()

    def show_progress(self):
        if self.generating and self.progress_dialog is not None and not self.progress_dialog.is_deleted:
            self.progress_dialog.open()

    def close(self):
        self.ticket += 1
        self.save_task = None
        if self.progress_dialog and not self.progress_dialog.is_deleted:
            self.progress_dialog.delete()
        self.progress_dialog = None
        if self.process and self.process.poll() is None:
            self.process.kill()
        self.process = None
        if self.route:
            app.remove_route(self.route)
        self.route = None
        self.source = b''
        self.draft = None
        self.saved_state = None
        self.busy = False
        self.generating = False
        if self.dialog and not self.dialog.is_deleted:
            self.dialog.close()
            self.dialog.delete()
        self.dialog = None
        self.on_draft = None
        self.close_source_editor = None
        if self.details is not None and not self.details.is_deleted:
            self.show_empty_details()

    async def dismiss(self):
        if self.busy and self.draft and not self.process:
            return False
        ticket = self.ticket
        if self.draft:
            await self.flush_changes(ticket)
        if ticket != self.ticket:
            return False
        if self.has_unsaved_changes() and not await confirm_discard(
            '작업을 닫고 저장하지 않은 변경을 버릴까요?', cancel_text='계속 검토', confirm_text='닫기',
        ):
            return False
        self.close()
        return True

    def journal_buttons(self, kind, files, close_editor=None):
        database = self.repo.database
        checked = None

        async def refresh(*, force=False):
            nonlocal checked
            owner = files.repository.record_id
            state = (owner, database.shared_write_revision)
            if not force and state == checked:
                return
            rows = await run.io_bound(self.repo.journal_transcripts, kind, owner) if owner is not None else []
            if files.is_deleted or files.repository.record_id != owner:
                return
            checked = state
            create.set_visibility(not rows)
            saved.set_visibility(bool(rows))
            return rows

        async def clicked(event):
            owner = files.repository.record_id
            try:
                rows = await refresh(force=True)
                if rows is None or not event.sender.visible:
                    return
                if not rows:
                    async def leave_source():
                        return files.is_deleted or not close_editor or await close_editor()
                    await self.open(close_source_editor=leave_source)
                    return
                row = rows[0]
                if len(rows) > 1:
                    with ui.dialog() as chooser, ui.card():
                        ui.label('저장된 축어록')
                        for item in rows:
                            ui.button(item['title'], on_click=lambda item=item: chooser.submit(item))
                        ui.button('닫기', on_click=chooser.close)
                    try:
                        row = await chooser
                    finally:
                        if not chooser.is_deleted:
                            chooser.delete()
                if not row or files.is_deleted or files.repository.record_id != owner:
                    return
                with files.client.content:
                    if self.busy or self.deleting:
                        ui.notify('진행 중인 작업이 끝난 후 열어 주세요.', type='warning')
                        return
                    if close_editor and not await close_editor():
                        return
                    if not (self.draft and self.inline and self.draft.id == row['id']):
                        await self.open(owner, row['created_at'], key=row['id'], inline=True, journal_kind=kind)
                    if self.draft and self.inline and self.draft.id == row['id']:
                        await self.show_page()
            except DatabaseError as error:
                ui.notify(str(error), type='negative')

        async def check_links():
            try:
                await refresh()
            except DatabaseError:
                if not files.is_deleted:
                    create.set_visibility(False)
                    saved.set_visibility(False)

        create = ui.button('녹음에서 축어록 만들기', icon='graphic_eq', on_click=clicked).props('outline')
        saved = ui.button('저장된 축어록', icon='description', on_click=clicked).props('outline')
        create.set_visibility(files.repository.record_id is None)
        saved.set_visibility(False)
        ui.timer(1, check_links, immediate=True)

    async def open(self, owner=None, created_at=None, on_draft=None, key=None, inline=False,
                   journal_kind='개인상담', close_source_editor=None):
        if self.busy or self.deleting or self.repo.database.is_locked:
            return
        if (self.source or self.draft) and not await self.dismiss():
            return
        self.close()
        self.prepare_details()
        self.inline = inline
        self.close_source_editor = close_source_editor
        ticket = self.ticket
        self.owner = owner if journal_kind == '개인상담' else None
        self.created_at, self.on_draft = created_at, on_draft
        self.filename = ''
        try:
            if key is not None:
                draft = await run.io_bound(self.repo.load, owner, key, journal_kind)
                if ticket != self.ticket:
                    return
                self.draft = draft
                self.source, self.filename = draft.audio, draft.filename
                self.saved_state = self.review_state(draft)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
            return
        if ticket != self.ticket or self.repo.database.is_locked:
            return
        if not self.draft:
            with ui.context.client.content, ui.dialog().props('persistent') as self.dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
                ui.label('새 축어록').classes('text-2xl font-bold')
                self.title_input = ui.input('* 축어록 제목').props('outlined maxlength=200').classes('w-full')
                ui.label('설정 > AI 탭에서 음성 모델을 먼저 설치해 주세요. 녹음은 이 기기에서 처리합니다.')
                self.count = ui.select(list(range(1, 13)), value=2, label='* 예상 화자 수').props('outlined').classes('w-48 max-w-full')
                self.upload = SecureUpload(label='* 녹음 선택 (WAV · MP3 · M4A, 최대 128MB · 2시간)',
                                           max_file_size=MAX_AUDIO_BYTES, on_upload=self.receive,
                                           auto_upload=True).props('accept=".wav,.mp3,.m4a"').classes('w-full')
                self.upload.on('removed', self.remove_upload, args=[])
                self.consent = ui.checkbox('녹음과 축어록 작성에 대한 동의를 확인했습니다.')
                self.status = ui.label().props('role=status')
                with ui.row().classes('w-full justify-end'):
                    ui.button('취소', on_click=self.dismiss).props('flat')
                    ui.button('확인', on_click=self.convert)
            self.dialog.open()
            return
        self.build_review()

    def build_review(self):
        if self.inline:
            self.details.clear()
            container = self.details
        else:
            with ui.context.client.content, ui.dialog().props('maximized') as self.dialog:
                container = ui.card().classes('transcript-content-card w-full max-w-5xl mx-auto p-0')
                self.review_card = container
            self.dialog.open()
        with container:
            with ui.row().classes('w-full items-center justify-between px-6 pt-6'):
                ui.label(self.draft.title).classes('min-w-0 flex-1 text-2xl font-bold break-words')
                with ui.row().classes('items-center gap-2'):
                    self.journal_button = ui.button('일지로 이동', icon='open_in_new', on_click=self.go_to_journal).props('outline')
                    self.link_button = ui.button(icon='link', on_click=self.link_journal).props('outline')
                    self.update_journal_buttons()
            self.review = ui.column().classes('transcript-review w-full min-w-0 min-h-0 flex-nowrap')
            self.render()

    def update_journal_buttons(self):
        self.journal_button.set_visibility(self.draft.has_journal)
        self.link_button.set_text('일지 연결됨' if self.draft.has_journal else '상담 일지 연결')

    async def go_to_journal(self):
        if self.busy or self.deleting or not self.draft:
            return
        ticket = self.ticket
        try:
            journal = await run.io_bound(self.repo.linked_journal, self.draft.id)
            if ticket != self.ticket:
                return
            if journal is None:
                self.draft.has_journal = False
                self.update_journal_buttons()
                ui.notify('연결된 일지가 없습니다.', type='warning')
                return
            with self.details.client.content:
                if self.close_source_editor and not await self.close_source_editor():
                    return
                self.close_source_editor = None
                if not self.inline:
                    self.details.clear()
                    self.review_card.move(self.details)
                    self.dialog.delete()
                    self.dialog = None
                    self.inline = True
                await self.open_journal(*journal)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')

    async def link_journal(self):
        if self.busy or self.deleting or not self.draft:
            return
        ticket = self.ticket
        self.busy = True
        try:
            if self.draft.has_journal:
                if not await confirm_discard(
                    '축어록과 일지의 내용은 그대로 유지됩니다.',
                    title='일지 연결을 해제할까요?', confirm_text='연결 해제', cancel_text='취소',
                ):
                    return
                selection = dict(kind=None, subject=None, journal=None)
            else:
                options = await run.io_bound(self.repo.link_options)
                if ticket != self.ticket:
                    return
                selection = await choose_journal_link(options, self.draft.title)
            if selection is None or ticket != self.ticket:
                return
            async with self.save_lock:
                if ticket != self.ticket:
                    return
                draft = deepcopy(self.draft)
                key, revision, owner, created_at = await run.io_bound(self.repo.link, draft, **selection)
                if ticket != self.ticket:
                    return
                if draft.id is None:
                    self.saved_state = self.review_state(draft)
                self.draft.id, self.draft.revision = key, revision
                self.owner, self.created_at = owner, created_at
                self.draft.has_journal = selection['kind'] is not None
            self.update_journal_buttons()
            await self.reload()
        except (DatabaseError, ValueError) as error:
            if ticket == self.ticket:
                ui.notify(str(error), type='negative')
        finally:
            if ticket == self.ticket:
                self.busy = False

    def remove_upload(self):
        self.upload_revision += 1
        if self.busy or self.draft:
            return
        self.source = b''
        self.filename = ''
        self.status.text = ''

    async def receive(self, event):
        if self.busy or self.draft:
            return
        ticket, revision = self.ticket, self.upload_revision
        if Path(event.file.name).suffix.lower() not in MIME:
            self.source = b''
            self.filename = ''
            self.status.text = 'WAV, MP3 또는 M4A 파일을 선택해 주세요.'
            self.upload.reset()
        else:
            content = await event.file.read()
            if ticket != self.ticket or revision != self.upload_revision:
                return
            self.source = content
            self.filename = event.file.name
            self.status.text = ''

    async def convert(self):
        if self.busy or self.draft:
            return
        if not self.consent.value:
            self.status.text = ''
            ui.notify('녹음과 축어록 작성에 대한 동의를 확인해 주세요.', type='warning')
            return
        if not self.source:
            self.status.text = '녹음 파일을 선택해 주세요.'
            return
        self.title = self.title_input.value.strip()
        if not self.title:
            self.status.text = '축어록 제목을 입력해 주세요.'
            return
        ticket = self.ticket
        acceleration = selected_acceleration()
        self.busy = True
        try:
            model = await asyncio.to_thread(selected_model, require_installed=True)
        except ValueError as error:
            if ticket == self.ticket:
                self.status.text = ''
                ui.notify(str(error), type='warning', timeout=8000)
            return
        finally:
            if ticket == self.ticket:
                self.busy = False
        if ticket != self.ticket or self.repo.database.is_locked:
            return
        self.busy = True
        self.generating = True
        self.worker_error = False
        speakers = self.count.value
        self.input_status = self.status
        self.dialog.close()
        with ui.context.client.content, ui.dialog().props('persistent') as self.progress_dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
            ui.label('축어록 생성 중').classes('text-xl font-bold')
            self.status = ui.label('모델 확인 중…').props('role=status aria-live=polite')
            self.progress_bar = ui.linear_progress(value=0).classes('w-full').props('indeterminate')
            self.progress_text = ui.label('처리 준비 중')
            started_at = monotonic()
            elapsed_label = ui.label('경과 시간 0:00:00').classes('tabular-nums')

            def update_elapsed():
                elapsed = timedelta(seconds=int(monotonic() - started_at))
                elapsed_label.set_text(f'경과 시간 {elapsed}')

            elapsed_timer = ui.timer(1, update_elapsed)
            self.finish_button = ui.button('파일 유지하고 다시 시도', on_click=self.retry).props('outline')
            self.finish_button.set_visibility(False)
            with ui.row().classes('w-full justify-end'):
                ui.button('숨기기', on_click=self.progress_dialog.close).bind_visibility_from(self, 'generating')
                ui.button('작업 취소', on_click=self.dismiss).props('flat')
        self.progress_dialog.open()
        try:
            await self._run_transcription(ticket, speakers, model, acceleration)
        except (OSError, ValueError):
            if self.ticket == ticket:
                self.status.text = '변환 작업을 완료하지 못했습니다.'
        finally:
            if not elapsed_timer.is_deleted:
                elapsed_timer.cancel()
                update_elapsed()
            if self.ticket == ticket:
                self.busy = False
                self.generating = False
                self.process = None
                if not self.draft:
                    self.progress_bar.props(remove='indeterminate')
                    self.finish_button.set_visibility(True)
                    if not self.progress_dialog.value:
                        ui.notify(self.status.text, type='negative')
                        self.progress_dialog.open()

    async def _run_transcription(self, ticket, speakers, model, acceleration):
        args = [sys.executable]
        if not getattr(sys, 'frozen', False):
            args.append(str(Path(__file__).resolve().parents[3] / 'main.py'))
        # A native driver can terminate the worker without raising a Python
        # exception. Retry only a GPU crash, never cancellation or an input error.
        for mode in (('auto', 'cpu') if acceleration == 'auto' else (acceleration,)):
            events = SimpleQueue()
            process = subprocess.Popen([*args, '--transcribe', str(speakers), model, mode],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.process = process
            task = asyncio.create_task(asyncio.to_thread(_stream_worker, process, self.source, events))
            while not task.done():
                await asyncio.sleep(0.2)
                if ticket == self.ticket and not self.repo.database.is_locked:
                    await self.consume(events)
                elif self.process is process:
                    self.close()
            provider = await task
            if ticket != self.ticket or self.repo.database.is_locked:
                return
            await self.consume(events)
            if ticket != self.ticket or self.draft or self.worker_error or self.repo.database.is_locked:
                return
            if provider in GPU_BACKENDS and mode == 'auto':
                self.status.text = 'GPU 작업이 중단되어 CPU로 다시 시작합니다.'
                continue
            self.status.text = (GPU_UNAVAILABLE if provider in GPU_BACKENDS else
                                '변환 작업이 중단되었습니다. 녹음과 모델을 확인해 주세요.')
            return

    def retry(self):
        if self.busy:
            return
        error = self.status.text
        if self.progress_dialog and not self.progress_dialog.is_deleted:
            self.progress_dialog.delete()
        self.progress_dialog = None
        self.status = self.input_status
        self.status.text = error
        self.dialog.open()

    async def consume(self, events):
        while True:
            try:
                event = events.get_nowait()
            except Empty:
                return
            if 'segments' in event:
                rows = event['segments']
                roles = {row['speaker']: '화자 ' + row['speaker'] for row in rows}
                self.draft = Transcript(self.filename, roles, rows, audio=self.source, title=self.title)
                draft = self.draft
                ticket = self.ticket
                try:
                    # 변환 결과는 회기 삭제 여부와 관계없이 먼저 독립적으로 보관한다.
                    draft.id = await run.io_bound(self.repo.save, None, None, draft)
                    saved = True
                except DatabaseError:
                    saved = False
                if ticket != self.ticket or self.repo.database.is_locked:
                    return
                if saved:
                    draft.revision = 1
                    self.owner = None
                    self.on_draft = None
                    self.created_at = None
                    self.saved_state = self.review_state(draft)
                if not self.progress_dialog.value:
                    self.inline = True
                client = self.progress_dialog.client
                self.progress_dialog.delete()
                self.progress_dialog = None
                self.dialog.delete()
                with client.content:
                    self.build_review()
                    if saved:
                        ui.notify('축어록 생성이 완료되었습니다.', type='positive')
                    else:
                        ui.notify('축어록은 생성했지만 자동 저장에 실패했습니다.', type='negative')
                await self.reload()
            else:
                if 'error' in event:
                    self.worker_error = True
                    if event['error'] == MODEL_INSTALL_NOTICE:
                        ui.notify(MODEL_INSTALL_NOTICE, type='warning', timeout=8000)
                self.status.text = event.get('error') or event['progress']
                fraction = event.get('fraction')
                if fraction is None:
                    self.progress_bar.props('indeterminate')
                    self.progress_text.text = ''
                else:
                    self.progress_bar.props(remove='indeterminate')
                    self.progress_bar.set_value(fraction)
                    self.progress_text.text = f'현재 단계 {fraction:.0%}'

    def audio_player(self):
        # A short-lived, unguessable, range-capable route. Never publish a local path.
        self.route = '/transcript-audio/' + secrets.token_urlsafe(32)
        route = self.route
        @app.get(route, include_in_schema=False)
        def media(request: Request):
            content = self.source
            if self.route != route or self.repo.database.is_locked or not content:
                return Response(status_code=404)
            headers = {'Cache-Control': 'no-store', 'Accept-Ranges': 'bytes'}
            start, stop = 0, len(content)
            requested = request.headers.get('range')
            if requested:
                import re
                match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
                if not match:
                    return Response(status_code=416)
                start = int(match[1])
                if match[2]:
                    stop = min(stop, int(match[2]) + 1)
                if start >= stop:
                    return Response(status_code=416)
                headers['Content-Range'] = f'bytes {start}-{stop - 1}/{len(content)}'
            headers['Content-Length'] = str(stop - start)
            def chunks():
                for offset in range(start, stop, 65536):
                    if self.route != route or self.repo.database.is_locked:
                        return
                    yield content[offset:min(offset + 65536, stop)]
            return StreamingResponse(chunks(), headers=headers, status_code=206 if requested else 200,
                                     media_type=MIME[Path(self.filename).suffix.lower()])
        return ui.audio(route).classes('w-full px-6 shrink-0')

    def render(self):
        ui.add_css('''
            .transcript-bubble,
            .transcript-bubble .q-message-container,
            .transcript-bubble .q-message-container > div,
            .transcript-bubble .q-message-text,
            .transcript-bubble .q-message-text-content {
                min-width: 0;
                max-width: 100%;
                box-sizing: border-box;
                overflow-wrap: anywhere;
            }
            .transcript-bubble .q-message-text-content {
                width: 100%;
            }
            .transcript-insert {
                width: 100%;
                height: 22px;
                min-height: 22px;
                color: var(--app-primary-accent, var(--q-primary));
                opacity: 0;
            }
            .transcript-messages[data-first="0"] > .transcript-message-block:first-child > .transcript-insert {
                display: none;
            }
            .transcript-insert:hover, .transcript-insert:focus-visible,
            .transcript-insert-empty { opacity: 1; }
            .transcript-insert:not(.transcript-insert-empty) {
                height: 11px;
                min-height: 11px;
                padding-block: 0;
            }
            .transcript-insert:not(.transcript-insert-empty) .q-icon { font-size: 11px; }
            .transcript-insert .q-btn__content { gap: .6rem; }
            .transcript-insert .q-btn__content::before,
            .transcript-insert .q-btn__content::after {
                content: '';
                width: min(6rem, 25%);
                border-top: 1px dashed currentColor;
            }
            .transcript-inline-editor,
            .transcript-inline-editor .q-field__inner,
            .transcript-inline-editor .q-field__control,
            .transcript-inline-editor .q-field__control-container,
            .transcript-inline-editor .q-field__native {
                font: inherit;
                letter-spacing: inherit;
                color: inherit;
                line-height: inherit;
            }
            .transcript-edit-grid > .invisible::after { content: '\\200b'; }
            .transcript-inline-editor { contain: inline-size; }
            .transcript-inline-editor .q-field__inner,
            .transcript-inline-editor .q-field__control,
            .transcript-inline-editor .q-field__control-container {
                min-height: 0;
                height: auto;
                padding: 0;
            }
            .transcript-inline-editor textarea.q-field__native {
                min-height: 1lh;
                padding: 0;
                margin: 0;
                resize: none;
                overflow: hidden;
                white-space: pre-wrap;
                overflow-wrap: anywhere;
            }
            @supports (field-sizing: content) {
                .transcript-inline-editor textarea.q-field__native {
                    field-sizing: content;
                    height: auto !important;
                }
            }
        ''')
        draft = self.draft
        colors = ['blue-1', 'orange-1', 'purple-1', 'teal-1', 'pink-1', 'amber-1',
                  'cyan-1', 'lime-1', 'indigo-1', 'red-1', 'brown-1', 'blue-grey-1']
        speaker_colors = {key: colors[index % len(colors)] for index, key in enumerate(draft.roles)}

        speaker_updates = {}
        menu_target = None
        speaker_target = None
        editing_block = None
        finish_editing = None

        def speaker_color(key):
            return 'green-2' if draft.roles[key] in COUNSELOR_ROLES else speaker_colors.get(key, colors[0])

        def show_roles():
            summary.clear()
            edit_roles_button.set_enabled(bool(draft.roles))
            with summary:
                if len(draft.roles) > 4:
                    counselors = sum(role in COUNSELOR_ROLES for role in draft.roles.values())
                    clients = sum(role.startswith('내담자') for role in draft.roles.values())
                    parts = [f'화자 {len(draft.roles)}명']
                    for label, count in [('상담자', counselors), ('내담자', clients),
                                         ('기타 역할', len(draft.roles) - counselors - clients)]:
                        if count:
                            parts.append(f'{label} {count}명')
                    ui.label(' · '.join(parts))
                else:
                    for key, role in draft.roles.items():
                        with ui.row().classes('items-center gap-1 flex-nowrap'):
                            ui.element('span').classes(f'rounded-full w-3 h-3 border border-slate-400 bg-{speaker_color(key)}')
                            ui.label(f'화자 {key} · {role}' if role != f'화자 {key}' else role)

        async def edit_roles():
            examples = {}
            for segment in draft.segments:
                if segment['speaker'] not in examples and segment['text'].strip():
                    examples[segment['speaker']] = segment['text'].strip()
            with ui.dialog() as dialog, ui.card().classes('w-full max-w-2xl max-h-[85vh] flex-nowrap gap-3 p-5'):
                ui.label('화자 역할 편집').classes('text-xl font-bold')
                ui.label('역할을 바꾸면 해당 화자의 모든 발화에 적용됩니다.').classes('text-sm')
                with ui.column().classes('w-full min-h-0 overflow-y-auto gap-0'):
                    for key, role in draft.roles.items():
                        with ui.row().classes('w-full items-center py-3 gap-3'):
                            with ui.column().classes('flex-1 min-w-0 gap-1'):
                                ui.label(f'화자 {key}').classes('font-semibold')
                                ui.label(examples.get(key, '아직 발화가 없습니다.')).classes('text-sm line-clamp-2 break-words')
                            selector = ui.select(ROLE_OPTIONS, value=role if role in ROLE_OPTIONS else None,
                                                 on_change=lambda e, k=key: change_role(k, e)).props(
                                'outlined dense').classes('w-32 max-w-full')
                            selector.props['aria-label'] = f'화자 {key} 역할'
                            if role not in ROLE_OPTIONS:
                                selector.props['display-value'] = role
                        ui.separator()
                ui.button('닫기', on_click=dialog.close).props('flat').classes('self-end')
            try:
                await dialog
            finally:
                if not dialog.is_deleted:
                    dialog.delete()

        def change_role(key, event):
            event.sender.props(remove='display-value')
            draft.roles[key] = event.value
            self.schedule_save()
            show_roles()
            for update in speaker_updates.values():
                update()

        def insert_message(index, speaker):
            previous = draft.segments[index - 1] if index else None
            following = draft.segments[index] if index < len(draft.segments) else None
            start = previous['end'] if previous else 0
            if following:
                start = min(start, following['start']) if previous else following['start']
            if speaker not in draft.roles:
                draft.roles[speaker] = '화자 ' + speaker
                show_roles()
            segment = dict(speaker=speaker, text='', start=start, end=start, overlap=False)
            draft.segments.insert(index, segment)
            self.schedule_save()
            window.inserted(index, segment)
            empty_button.set_visibility(False)

        def message_index(row):
            # 편집 중에는 발화 객체 자체를 식별자로 써서 값이 같은 발화도 구분한다.
            return next((i for i, segment in enumerate(draft.segments) if segment is row), None)

        def insert_relative(after):
            if menu_target is None:
                return
            row, _ = menu_target
            position = message_index(row)
            if position is not None:
                insert_message(position + int(after), row['speaker'])

        def delete_message():
            nonlocal menu_target
            if menu_target is None:
                return
            row, _ = menu_target
            menu_target = None
            position = message_index(row)
            if position is None:
                return
            del draft.segments[position]
            self.schedule_save()
            window.deleted(row)
            empty_button.set_visibility(not draft.segments)

        def remove_message(block):
            nonlocal menu_target, speaker_target
            if block is editing_block:
                finish_editing()
            if menu_target and menu_target[1] is block:
                menu_target = None
                message_menu.close()
            if speaker_target is block:
                speaker_target = None
                speaker_menu.close()
                speaker_menu.clear()
                speaker_menu.props.pop('target', None)
            del speaker_updates[block]

        def build_message(row, editing):
            block = ui.column().classes('transcript-message-block w-full min-w-0 gap-0')

            def select_message():
                nonlocal menu_target
                menu_target = row, block

            def insert_between():
                position = message_index(row)
                if position is not None and position > 0:
                    insert_message(position, draft.segments[position - 1]['speaker'])

            with block:
                ui.button(icon='add', on_click=insert_between).props(
                    'flat dense no-caps size=sm aria-label="말풍선 추가"').classes('transcript-insert')
                stamp = timestamp(row['start'])
                with ui.chat_message(stamp=stamp).props(
                        'text-color=grey-10').classes('transcript-bubble w-full min-w-0 max-w-full') as bubble:
                    bubble.on('contextmenu', select_message, js_handler=f'''event => {{
                        if (!event.target.closest('.q-message-text')) return;
                        event.preventDefault();
                        emit();
                        getElement({message_menu.id}).show(event);
                    }}''')
                    with ui.column().classes('gap-1 min-w-0 max-w-full'):
                        if row['overlap']:
                            ui.label('겹침 검토').classes('text-xs')
                        with ui.element('div').classes('transcript-edit-grid relative grid max-w-full').style(
                                'width: max-content; min-width: 1ch; grid-template-columns: minmax(0, 1fr)') as grid:
                            text = ui.label(row['text'] or '내용을 입력하세요.').classes(
                                'col-start-1 row-start-1 whitespace-pre-wrap cursor-text').style(
                                    'overflow-wrap: anywhere').props(
                                    'tabindex=0 role=button aria-label="발화 내용 편집"')

                        def begin_edit(event):
                            nonlocal finish_editing, editing_block
                            if finish_editing:
                                finish_editing()

                            def edit_text(event):
                                if finish_editing is not finish_edit:
                                    return
                                row['text'] = event.value
                                self.schedule_save()
                                text.set_text(event.value or ' ')

                            def finish_edit():
                                nonlocal finish_editing, editing_block
                                if finish_editing is not finish_edit:
                                    return
                                finish_editing = None
                                editing_block = None
                                editor.delete()
                                text.classes(remove='invisible')
                                text.props('tabindex=0', remove='aria-hidden')
                                text.set_text(row['text'] or '내용을 입력하세요.')

                            # 이전 입력칸의 지연된 변경·blur는 새 편집에 적용하지 않는다.
                            finish_editing = finish_edit
                            editing_block = block
                            with grid:
                                editor = ui.textarea(value=row['text'], on_change=edit_text).props(
                                    'autogrow rows=1 borderless dense hide-bottom-space aria-label="발화 내용"').classes(
                                        'transcript-inline-editor col-start-1 row-start-1 w-full min-w-0')
                            editor.on('click.stop', js_handler='() => {}')
                            editor.on('blur', finish_edit, js_handler=AFTER_INPUT)
                            editor.on('keydown.escape.stop', finish_edit, js_handler=AFTER_INPUT)
                            text.set_text(row['text'] or ' ')
                            text.classes(add='invisible')
                            text.props('tabindex=-1 aria-hidden=true')
                            offset = event.args if event is not None and isinstance(event.args, int) else None
                            ui.run_javascript(f'''requestAnimationFrame(() => {{
                                const input = getHtmlElement({editor.id});
                                if (!input) return;
                                if ({json.dumps(event is None)}) input.scrollIntoView({{block: 'nearest'}});
                                input.focus({{preventScroll: true}});
                                const offset = {json.dumps(offset)};
                                if (offset !== null) input.setSelectionRange(offset, offset);
                            }})''')

                        text.on('click', begin_edit, js_handler=CLICK_TEXT_OFFSET)
                        text.on('keydown.enter.stop.prevent', begin_edit, js_handler=AFTER_INPUT)
                        if editing:
                            begin_edit(None)
                    with bubble.add_slot('name'):
                        with ui.row().classes('items-center gap-1 flex-nowrap') as heading:
                            change_button = ui.button(icon='record_voice_over').props(
                                'flat round dense size=sm aria-label="이 발화의 화자 변경"')
                            change_button.tooltip('이 발화의 화자 변경')
                            name = ui.label()

                        def update_speaker():
                            key = row['speaker']
                            role = draft.roles[key]
                            counselor = role in COUNSELOR_ROLES
                            bubble.props['sent'] = counselor
                            bubble.props['bg-color'] = speaker_color(key)
                            heading.classes(remove='justify-end justify-start',
                                            add='justify-end' if counselor else 'justify-start')
                            name.set_text(role)

                        def change_speaker(event):
                            if event.sender.is_deleted or block.is_deleted:
                                return
                            row['speaker'] = event.value
                            self.schedule_save()
                            update_speaker()
                            speaker_menu.close()

                        def open_speaker_menu():
                            nonlocal speaker_target
                            speaker_target = block
                            speaker_menu.clear()
                            speaker_menu.props['target'] = f'#{change_button.html_id}'
                            with speaker_menu:
                                ui.select(dict(draft.roles), value=row['speaker'], label='화자',
                                          on_change=change_speaker).classes('w-48')
                            speaker_menu.open()

                        change_button.on_click(open_speaker_menu)
                        speaker_updates[block] = update_speaker
                        update_speaker()
                    if player:
                        with bubble.add_slot('stamp'):
                            def play(start=row['start']):
                                player.seek(start)
                                player.play()

                            ui.button(stamp, icon='play_arrow', on_click=play).props(
                                f'flat dense no-caps size=sm aria-label="{stamp}부터 재생"')
            return block

        with self.review:
            player = self.audio_player() if self.source else None
            with ui.row().classes('w-full items-center gap-3 px-6 shrink-0'):
                ui.label('화자 역할').classes('font-semibold')
                summary = ui.row().classes('flex-1 items-center gap-x-3 gap-y-1 text-sm')
                edit_roles_button = ui.button('역할 편집', icon='edit', on_click=edit_roles).props('flat dense no-caps')
                show_roles()
            with ui.element('div').classes('scroll-frame grid w-full min-h-24'):
                with shadow_scroll().classes('transcript-content-scroll px-6 pb-6'):
                    window = TranscriptWindow(draft.segments, build_message, remove_message)
                    empty_button = ui.button(icon='add', on_click=lambda: insert_message(0, next(iter(draft.roles), '1'))).props(
                        'flat dense no-caps size=sm aria-label="말풍선 추가"').classes('transcript-insert transcript-insert-empty')
                    empty_button.set_visibility(not draft.segments)
            # Quasar는 메뉴의 부모 안쪽 클릭을 무시하므로 편집 영역과 별도의 앵커를 둔다.
            with ui.element('div').classes('hidden'), ui.context_menu().props(
                    'no-parent-event no-refocus auto-close') as message_menu:
                ui.menu_item('위에 말풍선 추가', on_click=lambda: insert_relative(False), auto_close=False)
                ui.menu_item('아래에 말풍선 추가', on_click=lambda: insert_relative(True), auto_close=False)
                ui.menu_item('말풍선 삭제', on_click=delete_message, auto_close=False).classes('text-negative')
            speaker_menu = ui.menu().props('no-parent-event')
            window.show()

    async def export(self, event):
        if self.draft and self.draft.id == event.args:
            filename, content = self.draft.filename, plain_text(self.draft)
        else:
            try:
                filename, content = await run.io_bound(self.repo.export_text, event.args)
            except DatabaseError as error:
                ui.notify(str(error), type='negative')
                return
        ui.download(content.encode('utf-8'), Path(filename).stem + '-축어록.txt')

    def schedule_save(self):
        transcript_autosave.schedule_save(self)

    async def flush_changes(self, ticket):
        try:
            await transcript_autosave.flush_changes(self, ticket)
        except DatabaseError as error:
            if ticket == self.ticket and not self.review.is_deleted:
                with self.review.client.content:
                    ui.notify(f'축어록 자동 저장에 실패했습니다. {error}', type='negative')
