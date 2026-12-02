"""로컬 녹음 변환과 회기별 축어록 검토."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import secrets
import subprocess
import sys
from time import monotonic

from fastapi import Request
from nicegui import app, ui, run
from starlette.responses import Response, StreamingResponse

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.repositories.journals.transcript_repo import Transcript, TranscriptRepository, plain_text, timestamp
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.services.transcription import MAX_AUDIO_BYTES
from maeumnarae.views.journals.transcript_link_dialog import choose_journal_link
from maeumnarae.views.shared.search_fields import search_input

MIME = {'.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4'}


class TranscriptView:
    def __init__(self, database):
        self.repo = TranscriptRepository(database)
        self.dialog = self.process = self.route = None
        self.source = b''
        self.draft = None
        self.busy = False
        self.generating = False
        self.deleting = False
        self.ticket = 0
        self.table = None
        self.progress_dialog = None
        self.upload_revision = 0
        self.saved_state = None

    def review_state(self, draft):
        return deepcopy((draft.title, draft.roles, draft.segments))

    def has_unsaved_changes(self):
        if self.draft is not None:
            return self.draft.id is None or self.review_state(self.draft) != self.saved_state
        return bool(self.source)

    def build(self):
        with ui.column().classes('w-full gap-5 p-4 md:p-8'):
            ui.label('녹음 축어록').classes('text-3xl font-bold text-slate-800')
            with ui.element('div').classes('w-full grid grid-cols-1 lg:grid-cols-[2fr_3fr] items-start gap-6'):
                with ui.card().classes('w-full min-w-0 rounded-2xl shadow-sm p-5'):
                    with ui.row().classes('w-full items-center justify-between'):
                        ui.label('축어록 목록').classes('text-xl font-bold')
                        ui.button('새 축어록', icon='add', on_click=lambda: self.open(inline=True)).bind_visibility_from(
                            self, 'generating', value=False)
                        with ui.button().props('disable aria-label="작업 중"').bind_visibility_from(self, 'generating'):
                            ui.spinner(size='1em', color='white').classes('q-mr-sm')
                            ui.label('작업 중')
                    self.table = ui.table(columns=[
                        dict(name=k, label=v, field=k, align='left', sortable=True)
                        for k, v in [('title', '제목'), ('name', '대상'), ('day', '상담일')]
                    ] + [dict(name='actions', label='', field='id', align='right')], rows=[], row_key='id', pagination=10).classes('w-full').props(
                        'flat no-data-label="저장된 축어록이 없습니다" no-results-label="검색 결과가 없습니다"')
                    with self.table.add_slot('top'):
                        search_input('축어록 검색').props('outlined dense clearable').classes('w-full').bind_value(self.table, 'filter')
                    self.table.on('rowClick', self.select_row, js_handler='(event, row) => emit(row.id)')
                    self.table.add_slot('body-cell-actions', '''
                        <q-td :props="props">
                            <q-btn flat dense color="negative" icon="delete_outline" label="삭제"
                                   aria-label="축어록 삭제" @click.stop="$parent.$emit('delete_transcript', props.row.id)" />
                        </q-td>
                    ''')
                    self.table.on('delete_transcript', self.delete_transcript)
                    self.list_status = ui.label().props('role=status')
                with ui.card().classes('transcript-content-card w-full min-w-0 rounded-2xl shadow-sm p-0'):
                    with ui.column().classes('transcript-content-scroll w-full min-h-0 flex-nowrap overflow-y-auto p-6 gap-4'):
                        self.details = ui.column().classes('w-full')
                        self.show_empty_details()
        ui.timer(0, self.reload, once=True)

    def show_empty_details(self):
        self.details.clear()
        with self.details:
            ui.label('축어록 내용').classes('text-xl font-bold')
            ui.separator()
            ui.label('왼쪽 목록에서 축어록을 선택해 주세요.').classes('text-slate-500')

    async def reload(self):
        try:
            rows = await run.io_bound(self.repo.overview)
            if self.repo.database.is_locked or self.table.is_deleted:
                return
            for row in rows:
                row['day'] = datetime.fromisoformat(row['starts_at']).astimezone(timezone(timedelta(hours=9))).strftime('%Y-%m-%d') if row['starts_at'] else ''
            self.table.rows = rows
            self.table.update()
        except DatabaseError as error:
            self.list_status.text = str(error)

    async def select_row(self, event):
        row = next((row for row in self.table.rows if row['id'] == event.args), None)
        if row is None:
            return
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

    def close(self):
        self.ticket += 1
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
        if self.table is not None and not self.details.is_deleted:
            self.show_empty_details()

    async def dismiss(self):
        if self.busy and self.draft and not self.process:
            return False
        if self.has_unsaved_changes():
            with ui.dialog().props('persistent') as confirm, ui.card():
                ui.label('작업을 닫고 저장하지 않은 변경을 버릴까요?')
                ui.button('계속 검토', on_click=lambda: confirm.submit(False))
                ui.button('닫기', on_click=lambda: confirm.submit(True))
            try:
                if not await confirm:
                    return False
            finally:
                confirm.delete()
        self.close()
        return True

    def journal_buttons(self, kind, files):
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
                    await self.open()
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
                if row and not files.is_deleted:
                    await self.open(owner, row['created_at'], key=row['id'], journal_kind=kind)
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

    async def open(self, owner=None, created_at=None, on_draft=None, key=None, inline=False, journal_kind='개인상담'):
        if self.busy or self.deleting:
            return
        if (self.source or self.draft) and not await self.dismiss():
            return
        self.close()
        self.inline = inline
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
                self.title_input = ui.input('축어록 제목').props('outlined maxlength=200').classes('w-full')
                ui.label('음성 모델이 없으면 변환을 시작할 때 자동으로 다운로드합니다. 녹음은 이 기기에서 처리합니다.')
                self.count = ui.select(list(range(1, 13)), value=2, label='예상 화자 수').props('outlined').classes('w-48 max-w-full')
                self.upload = SecureUpload(label='녹음 선택 (WAV · MP3 · M4A, 최대 128MB · 2시간)',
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
                container = ui.card().classes('w-full max-w-5xl mx-auto')
            self.dialog.open()
        with container:
            with ui.row().classes('w-full items-center justify-between'):
                ui.label(self.draft.title).classes('min-w-0 flex-1 text-2xl font-bold break-words')
                ui.button('상담 일지 연결', icon='link', on_click=self.link_journal).props('outline')
            self.status = ui.label().props('role=status')
            self.review = ui.column().classes('w-full min-w-0 max-w-full')
            with ui.row():
                ui.button('TXT 내보내기', on_click=self.export)
                ui.button('변경 내용 저장', on_click=self.save)
            self.render()

    async def link_journal(self):
        if self.busy or self.deleting or not self.draft:
            return
        ticket = self.ticket
        self.busy = True
        try:
            options = await run.io_bound(self.repo.link_options, self.draft.id)
            if ticket != self.ticket:
                return
            selection = await choose_journal_link(options, self.draft.title)
            if selection is None or ticket != self.ticket:
                return
            draft = deepcopy(self.draft)
            key, revision, owner, created_at = await run.io_bound(self.repo.link, draft, **selection)
            if ticket != self.ticket:
                return
            if draft.id is None:
                self.saved_state = self.review_state(draft)
            self.draft.id, self.draft.revision = key, revision
            self.owner, self.created_at = owner, created_at
            self.status.text = '일지 연결을 저장했습니다.' if selection['kind'] else '일지 연결을 해제했습니다.'
            ui.notify(self.status.text, type='positive')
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
        if not self.source or not self.consent.value:
            self.status.text = '동의 확인 및 녹음 선택이 필요합니다.'
            return
        self.title = self.title_input.value.strip()
        if not self.title:
            self.status.text = '축어록 제목을 입력해 주세요.'
            return
        ticket = self.ticket
        self.busy = True
        self.generating = True
        self.worker_error = False
        speakers = self.count.value
        self.input_status = self.status
        self.dialog.close()
        with ui.context.client.content, ui.dialog().props('persistent') as self.progress_dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
            ui.label('축어록 생성 중').classes('text-xl font-bold')
            ui.label(self.filename).classes('break-all')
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
        args = [sys.executable]
        if not getattr(sys, 'frozen', False):
            args.append(str(Path(__file__).resolve().parents[3] / 'main.py'))
        events = SimpleQueue()
        try:
            process = subprocess.Popen([*args, '--transcribe', str(speakers)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.process = process
            def execute(content):
                with process:
                    with process.stdin:
                        process.stdin.write(content)
                    for line in process.stdout:
                        events.put(json.loads(line))
            task = asyncio.create_task(asyncio.to_thread(execute, self.source))
            while not task.done():
                await asyncio.sleep(0.2)
                if ticket == self.ticket and not self.repo.database.is_locked:
                    await self.consume(events)
                elif self.process is process:
                    self.close()
            await task
            if self.ticket == ticket:
                await self.consume(events)
                if process.returncode or not self.draft and not self.worker_error:
                    self.status.text = '변환 작업이 중단되었습니다. 녹음과 모델을 확인해 주세요.'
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
                self.status.text = '축어록 저장 중…'
                draft = self.draft
                ticket = self.ticket
                try:
                    # 변환 결과는 회기 삭제 여부와 관계없이 먼저 독립적으로 보관한다.
                    draft.id = await run.io_bound(self.repo.save, None, None, draft)
                    draft.revision = 1
                    self.owner = None
                    self.on_draft = None
                    self.created_at = None
                    self.saved_state = self.review_state(draft)
                    saved = True
                except DatabaseError:
                    saved = False
                if ticket != self.ticket or self.repo.database.is_locked:
                    return
                if not self.progress_dialog.value:
                    self.inline = True
                client = self.progress_dialog.client
                self.progress_dialog.delete()
                self.progress_dialog = None
                self.dialog.delete()
                with client.content:
                    self.build_review()
                    if saved:
                        ui.notify('축어록 생성이 완료되어 자동 저장했습니다.', type='positive')
                    else:
                        ui.notify('축어록 생성은 완료했지만 자동 저장에 실패했습니다. 축어록 내용에서 다시 저장해 주세요.', type='warning')
                self.status.text = ('축어록이 자동 저장되었습니다. 상담 일지 연결과 내용을 검토해 주세요.'
                                    if saved else '자동 저장에 실패했습니다. 변경 내용 저장 버튼으로 다시 시도해 주세요.')
                if self.table is not None:
                    await self.reload()
            else:
                if 'error' in event:
                    self.worker_error = True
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
        return ui.audio(route).classes('w-full')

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
                white-space: pre-wrap;
                overflow-wrap: anywhere;
            }
        ''')
        draft = self.draft
        colors = ['blue-1', 'orange-1', 'purple-1', 'teal-1', 'pink-1', 'amber-1',
                  'cyan-1', 'lime-1', 'indigo-1', 'red-1', 'brown-1', 'blue-grey-1']
        speaker_colors = {key: colors[index % len(colors)] for index, key in enumerate(draft.roles)}

        def change_role(key, value):
            draft.roles[key] = value.strip() or '화자 ' + key
            messages.refresh()

        def change_speaker(row, value):
            row['speaker'] = value
            messages.refresh()

        @ui.refreshable
        def messages():
            for row in draft.segments:
                key = row['speaker']
                role = draft.roles[key]
                counselor = role in {'상담자', '상담교사', '상담사'}
                color = 'green-2' if counselor else speaker_colors[key]
                stamp = timestamp(row['start'])
                with ui.chat_message(stamp=stamp, sent=counselor).props(
                        f'bg-color={color} text-color=grey-10').classes('transcript-bubble w-full min-w-0 max-w-full') as bubble:
                    with ui.column().classes('gap-1 min-w-0 max-w-full'):
                        if row['overlap']:
                            ui.label('겹침 검토').classes('text-xs')
                        with ui.element('div').classes('grid max-w-full').style(
                                'width: max-content; min-width: 1ch; grid-template-columns: minmax(0, 1fr)'):
                            text = ui.label(row['text'] or '내용을 입력하세요.').classes(
                                'col-start-1 row-start-1 whitespace-pre-wrap cursor-text').style(
                                    'overflow-wrap: anywhere').props(
                                    'tabindex=0 role=button aria-label="발화 내용 편집"')

                            def edit_text(event, segment=row, label=text):
                                segment['text'] = event.value
                                label.set_text(event.value or ' ')

                            # The hidden label sizes the grid while the editor fills it.
                            editor = ui.textarea(value=row['text'], on_change=edit_text).props(
                                'autogrow borderless dense hide-bottom-space aria-label="발화 내용"').classes(
                                    'transcript-inline-editor col-start-1 row-start-1 w-0 min-w-full max-w-full')
                            editor.set_visibility(False)
                            editor.on('click.stop', js_handler='() => {}')

                        def begin_edit(label=text, field=editor, segment=row):
                            if field.visible:
                                return
                            label.set_text(segment['text'] or ' ')
                            label.classes(add='invisible')
                            label.props('tabindex=-1 aria-hidden=true')
                            field.set_visibility(True)
                            field.run_method('focus')

                        def finish_edit(label=text, field=editor, segment=row):
                            field.set_visibility(False)
                            label.classes(remove='invisible')
                            label.props('tabindex=0', remove='aria-hidden')
                            label.set_text(segment['text'] or '내용을 입력하세요.')

                        text.on('click', begin_edit)
                        text.on('keydown.enter.stop.prevent', begin_edit)
                        editor.on('blur', finish_edit)
                        editor.on('keydown.escape.stop', finish_edit)
                    with bubble.add_slot('name'):
                        with ui.row().classes('items-center gap-1 flex-nowrap').classes('justify-end' if counselor else 'justify-start'):
                            with ui.button(icon='record_voice_over').props(
                                    'flat round dense size=sm aria-label="화자 변경"'):
                                with ui.menu():
                                    ui.select({k: v for k, v in draft.roles.items()}, value=key,
                                              label='화자', on_change=lambda e, r=row: change_speaker(r, e.value)).classes('w-48')
                            ui.label(role)
                    if player:
                        with bubble.add_slot('stamp'):
                            def play(start=row['start']):
                                player.seek(start)
                                player.play()

                            ui.button(stamp, icon='play_arrow', on_click=play).props(
                                f'flat dense no-caps size=sm aria-label="{stamp}부터 재생"')

        with self.review:
            ui.label(draft.filename).classes('font-semibold')
            player = self.audio_player() if self.source else None
            with ui.row().classes('w-full gap-3'):
                for key, role in draft.roles.items():
                    options = list(dict.fromkeys([role, '상담자', '내담자', *[
                        '내담자 ' + str(index + 1) for index in range(len(draft.roles))]]))
                    ui.select(options, value=role, label='화자 ' + key + ' 역할',
                              with_input=True, new_value_mode='add-unique',
                              on_change=lambda e, k=key: change_role(k, e.value or '')).classes('w-48 max-w-full')
            with ui.column().classes('w-full min-w-0 max-w-full gap-2'):
                messages()

    def export(self):
        if self.draft:
            ui.download(plain_text(self.draft).encode('utf-8'), Path(self.filename).stem + '-축어록.txt')

    async def save(self):
        if self.busy or self.deleting or not self.draft:
            return
        self.busy = True
        ticket = self.ticket
        draft = deepcopy(self.draft)
        draft.audio = self.source
        saved_state = self.review_state(draft)
        try:
            key = await run.io_bound(self.repo.save, self.owner, self.created_at, draft)
            draft.id = key
            draft.revision += 1
            if self.ticket == ticket:
                self.draft.id = draft.id
                self.draft.revision = draft.revision
                self.saved_state = saved_state
                ui.notify('축어록을 저장했습니다.')
                self.status.text = '축어록을 저장했습니다.'
                if self.table is not None:
                    await self.reload()
        except DatabaseError as error:
            if self.ticket == ticket:
                self.status.text = str(error)
        finally:
            if self.ticket == ticket:
                self.busy = False

