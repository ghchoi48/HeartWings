"""저장 정보, 버전 선택·비교·복원과 종료 후 남은 임시본 검토."""

from contextlib import contextmanager
from html import escape
from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core.case_models import HTML_FIELDS, WORK_LABELS
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import FormData
from maeumnarae.core.rich_text import clean_html
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.services.case_management.report_diff import Difference, changed_span, differences
from maeumnarae.services.case_management.report_render import render_html
from maeumnarae.views.shared.confirm_dialog import confirm_discard


def _time(moment):
    return moment.astimezone(KST).strftime('%Y.%m.%d %H:%M:%S')


def _sessions(repo):
    return {key: f'{number}회기 · {_time(start)[:16]}' for key, (number, start) in repo.sessions().items()}


def _comparison(before, after, left, right, title=None):
    changes = differences(before, after)
    if title:
        changes.insert(0, title)
    ui.label(f'{left} → {right} · 변경 {len(changes)}건').classes('font-bold')
    if not changes:
        ui.label('표시할 텍스트가 같습니다.')
    ui.label('화면에 표시되는 항목과 본문 텍스트를 비교합니다. 글자 서식과 링크 주소는 제외합니다.').classes('text-sm')
    for change in changes:
        ui.separator()
        ui.label(change.label).classes('font-semibold')
        start, end = changed_span(change.before, change.after)
        with ui.row().classes('w-full gap-3 items-start'):
            for name, text in ((left, change.before), (right, change.after)):
                with ui.column().classes('flex-1 min-w-[min(16rem,100%)] gap-1'):
                    ui.label(name).classes('text-sm font-medium')
                    stop = len(text) - end
                    # 입력 문자열은 모든 조각을 이스케이프하고 강조 태그만 고정 출력한다.
                    line = (escape(text[:start]) + '<mark>' + escape(text[start:stop]) +
                            '</mark>' + escape(text[stop:])) if text else '미입력'
                    ui.html(line).classes('w-full whitespace-pre-wrap [overflow-wrap:anywhere]')


@contextmanager
def _panel(view, title):
    with view.card:
        dialog = ui.dialog()
    try:
        with dialog, ui.card().classes('w-[56rem] max-w-[96vw] max-h-[90vh] overflow-auto gap-3'):
            with ui.row().classes('w-full items-center justify-between'):
                ui.label(title).classes('text-lg font-bold')
                ui.button(icon='close', on_click=dialog.close).props('flat round aria-label=닫기').tooltip('닫기')
            yield dialog
    finally:
        if not dialog.is_deleted:
            dialog.delete()


def _pages(dialog, offset, size, more):
    if offset or more:
        with ui.row().classes('w-full justify-between'):
            ui.button('이전 목록', on_click=lambda: dialog.submit(('page', offset - size))).props('flat').set_enabled(
                offset > 0)
            ui.button('다음 목록', on_click=lambda: dialog.submit(('page', offset + size))).props('flat').set_enabled(more)


class ReportHistory:
    def __init__(self, view, modes):
        self.view = view
        self.modes = modes
        self.count = getattr(view.editor, 'draft_count', 0)
        with ui.element('div'):
            self.versions = ui.button('버전 기록', icon='history', on_click=self.open_versions).props(
                'flat align=left').classes('w-full')
            self.versions.set_enabled(view.case is not None)
            ui.tooltip('사례를 먼저 저장해 주세요.').bind_visibility_from(
                self.versions, 'enabled', backward=lambda v: not v)
        with view.card, ui.dialog() as info:
            info.on('before-show', self.load_sessions)
            with ui.card().classes('p-4 w-80 max-w-full gap-3'):
                ui.label('다음 정식 저장에 기록할 정보').classes('font-semibold')
                self.reason = ui.input('변경 사유 (선택)').props('outlined dense maxlength=500').classes('w-full')
                self.session = ui.select({}, label='관련 상담 회기 (선택)', clearable=True).props(
                    'outlined dense').classes('w-full')
                self.session.set_enabled(view.case is not None)
                ui.label('본문이 바뀔 때만 새 버전이 생깁니다.').classes('text-sm')
                ui.button('확인', on_click=info.close).classes('self-end').props('flat')
        ui.button('저장 정보', icon='edit_note', on_click=info.open).props('flat align=left')
        self.recovery = ui.button(icon='restore_page', on_click=self.open_drafts).props('flat align=left')
        self.update_count()
        self.keep = ui.button('임시저장 후 닫기', icon='save_as', on_click=view.keep_and_close).props('flat align=left')

    def update_count(self):
        self.recovery.text = f'임시본 {self.count}건 · 복구 또는 폐기'
        self.recovery.set_visibility(self.count > 0)

    async def load_sessions(self):
        view = self.view
        if view.live() and view.case:
            try:
                options = await run.io_bound(_sessions, CaseReportRepository(view.cases.database, view.case))
                if view.live():
                    self.session.set_options(options)
                    return options
            except DatabaseError:
                if view.live():
                    ui.notify('회기를 불러오지 못했습니다.', type='warning')
        return {}

    def committed(self):
        self.reason.value = ''
        self.session.value = None
        self.versions.enable()
        self.session.enable()

    async def open_drafts(self):
        await self._open(self._drafts)

    async def open_versions(self):
        await self._open(self._versions)

    async def _open(self, action):
        view = self.view
        if not view.live() or view.confirming or view.saving:
            return
        view.confirming = True
        view.card.props('inert')
        try:
            if view.autosave.first is not None:
                await view.autosave.flush()
            async with view.autosave.lock:
                if view.live():
                    await action()
        except (DatabaseError, ValueError, OSError) as error:
            if view.live():
                view.conflict |= isinstance(error, ConflictError)
                view.error.text = '자료를 처리하지 못했습니다. 작성한 내용은 유지됩니다. 다시 열어 확인하세요.'
        finally:
            view.confirming = False
            if view.live():
                view.card.props(remove='inert')

    async def _versions(self):
        view = self.view
        repo = CaseReportRepository(view.cases.database, view.case)
        mode = view.editor.source
        sessions = await run.io_bound(_sessions, repo)
        if not view.live():
            return
        current = await run.io_bound(repo.get, view.kind, mode)
        if not view.live():
            return
        if (current.revision if current else 0) != view.editor.revision:
            raise ConflictError('원본이 변경되었습니다.')
        target = current
        offset, size = 0, 10
        while view.live():
            rows = await run.io_bound(repo.versions, view.kind, mode, offset=offset, limit=size + 1)
            if not view.live():
                return
            with _panel(view, self.modes[mode] + ' · 버전 기록') as dialog:
                if current:
                    ui.label(f'현재 버전 {current.revision} · {_time(current.updated_at)} · {WORK_LABELS[current.review.state]}').classes('font-semibold')
                    ui.label(f'{current.change_reason or "사유 미기록"} · {sessions.get(current.counseling_id, "회기 미지정")}')
                    ui.button('현재본을 비교 기준으로', on_click=lambda: dialog.submit(('base', None))).props('flat dense')
                if target:
                    ui.label(f'비교 기준 · 버전 {target.revision}').classes('text-primary font-medium')
                if not rows:
                    ui.label('이전 버전이 없습니다.')
                for number, moment, reason, journal in rows[:size]:
                    ui.separator()
                    ui.label(f'버전 {number} · {_time(moment)} · {sessions.get(journal, "회기 미지정")}').classes(
                        'font-medium')
                    ui.label(reason or '사유 미기록').classes('whitespace-pre-wrap break-all')
                    with ui.row().classes('gap-2'):
                        for name, action in [('열람', 'read'), ('기준 선택', 'base'), ('차이 비교', 'diff'),
                                             ('복원', 'restore')]:
                            button = ui.button(name, on_click=lambda a=action, n=number: dialog.submit((a, n)))
                            button.props('dense outline' if action == 'restore' else 'dense flat')
                            if action == 'diff':
                                button.set_enabled(target is not None and target.revision != number)
                _pages(dialog, offset, size, len(rows) > size)
                result = await dialog
            if not result or not view.live():
                return
            action, number = result
            if action == 'page':
                offset = number
                continue
            selected = current if number is None else await run.io_bound(repo.version, view.kind, mode, number)
            if not view.live():
                return
            if action == 'base':
                target = selected
                continue
            with _panel(view, f'버전 {number} · {_time(selected.updated_at)}') as dialog:
                ui.label('작성 상태 · ' + WORK_LABELS[selected.review.state])
                if action == 'read':
                    ui.html(render_html(selected.data or selected.html)).classes('w-full break-words overflow-auto')
                else:
                    base = current if action == 'restore' else target
                    _comparison(base, selected, f'버전 {base.revision}' if base else '현재본 없음', f'버전 {number}')
                if action == 'restore':
                    ui.label('현재본을 이력에 남기고 선택한 내용을 새 버전으로 저장합니다. 상담 일정과 결과는 유지됩니다.')
                    if view.unsaved() or view.autosave.drafts:
                        ui.label('작성 중인 내용을 먼저 저장하거나 닫은 뒤 다시 열어 주세요.')
                    else:
                        ui.button('새 버전으로 복원', on_click=lambda: dialog.submit(True))
                ui.button('목록으로', on_click=dialog.close).props('flat')
                apply = await dialog
            if apply and view.live():
                await self.restore(repo, number)
                return

    async def restore(self, repo, number):
        view = self.view
        if not view.live() or view.unsaved() or view.autosave.drafts:
            return
        mode, revision = view.editor.source, view.editor.revision
        report = await run.io_bound(repo.restore, view.kind, mode, number, revision=revision,
                                    expected_updated_at=view.case.updated_at)
        if not view.live():
            return
        if report.revision == revision:
            ui.notify('현재본과 같아 새 버전을 만들지 않았습니다.')
            return
        if mode == 'legacy_html':
            values = {'updated_at': report.updated_at}
            if hasattr(view.case, HTML_FIELDS[view.kind]):
                values[HTML_FIELDS[view.kind]] = report.html
            view.case = view.case.model_copy(update=values)
        view.saved_case = view.case
        view.saved_times[mode] = report.updated_at.astimezone(KST)
        view.failed_source = None
        if mode == 'structured' and report.data.definition != getattr(view.editor.data, 'definition', None):
            ui.notify('작성 당시 서식을 복원했습니다. 다시 열어 확인하세요.')
            view.dialog.submit(view.case)
            return
        view.editor.saved(report)
        view.baseline[mode] = clean_html(report.html) if mode == 'legacy_html' else report.data
        self.apply(report)
        self.committed()
        ui.notify(f'복원 완료 · 새 버전 {report.revision}')

    async def _drafts(self):
        view = self.view
        repo = view.autosave.repo
        offset, size = 0, 5
        while view.live():
            rows = await run.io_bound(repo.drafts, view.kind, offset=offset, limit=size + 1)
            if not view.live():
                return
            with _panel(view, '임시본 확인') as dialog:
                ui.label('정식 저장한 원본과 비교한 뒤 복구하거나 폐기할 수 있습니다.')
                for draft in rows[:size]:
                    if draft in view.autosave.drafts.values():
                        continue
                    ui.separator()
                    ui.label(f'{self.modes[draft.format]} · {_time(draft.updated_at)} · {WORK_LABELS[draft.review.state]}')
                    if draft.case_title:
                        ui.label(draft.case_title).classes('break-all')
                    ui.button('차이 확인', on_click=lambda d=draft: dialog.submit(('review', d))).props('outline dense')
                _pages(dialog, offset, size, len(rows) > size)
                result = await dialog
            if not result or not view.live():
                return
            action, draft = result
            if action == 'page':
                offset = draft
                continue
            source = draft.format
            current = view.editor.original if source == 'structured' else view.editor.legacy
            with _panel(view, f'{self.modes[source]} · {_time(draft.updated_at)}') as dialog:
                if draft.base_revision != view.editor.revision_for(source):
                    ui.label('임시저장 이후 원본이 변경되었습니다. 복구하면 현재본을 기준으로 다시 편집합니다.').classes(
                        'font-bold')
                title = (Difference('사례명', view.initial_title, draft.case_title)
                         if draft.case_title is not None and draft.case_title != view.initial_title else None)
                _comparison(current, draft, '현재본', '임시본', title)
                ui.label('복구한 내용은 편집기에만 반영됩니다. 정식 저장 전까지 원본은 유지됩니다.')
                problem = self.problem(draft)
                if problem:
                    ui.label(problem)
                with ui.row():
                    ui.button('임시본 복구', on_click=lambda: dialog.submit('recover')).set_enabled(not problem)
                    ui.button('임시본 폐기', color='negative', on_click=lambda: dialog.submit('discard')).props('outline')
                    ui.button('목록으로', on_click=dialog.close).props('flat')
                action = await dialog
            if not view.live():
                return
            if action == 'recover':
                await self.recover(draft)
                return
            if action == 'discard' and await confirm_discard('이 임시본을 영구히 폐기할까요?', confirm_text='폐기'):
                if view.live():
                    await run.io_bound(repo.discard, draft.kind, source, draft.session_id, draft.revision)
                    if view.live():
                        self.count = max(0, self.count - 1)
                        self.update_count()
                return

    def problem(self, draft):
        view = self.view
        if (view.changed(draft.format)
                or draft.format in view.autosave.drafts or draft.case_title is not None
                and view.title.value not in (view.initial_title, draft.case_title)):
            return '현재 작성 중인 내용을 먼저 저장해 주세요.'
        if draft.format == 'structured':
            data = view.editor.data
            if (not isinstance(data, FormData) or not isinstance(draft.data, FormData)
                    or (view.editor.original and draft.data.definition != data.definition)):
                return '현재 서식으로 편집할 수 없는 임시본입니다.'
            if view.editor.original and any(f.type == 'linked' and data.values.get(f.id) != draft.data.values.get(f.id)
                                            for f in data.definition.fields()):
                return '현재 문서의 연동 정보가 달라 복구할 수 없습니다.'
        return ''

    async def recover(self, draft):
        view = self.view
        if not view.live() or self.problem(draft) or not view.body.capture():
            return
        mode = draft.format
        adopted = await run.io_bound(view.autosave.repo.recover, draft, uuid4().hex, view.editor.revision_for(mode))
        if not view.live():
            return
        view.autosave.drafts[mode] = adopted
        view.autosave.saved_at = adopted.updated_at
        self.count = max(0, self.count - 1)
        self.update_count()
        if adopted.case_title is not None:
            view.title.value = adopted.case_title
            view.autosave.title_source = mode
        self.apply(adopted)
        view.autosave.show('임시본 복구 완료')

    def apply(self, report):
        view = self.view
        view.editor.switch(report.format)
        if report.format == 'legacy_html':
            view.editor.set_html(clean_html(report.html))
        else:
            if view.editor.data.definition != report.data.definition:
                view.replace_form(report.data)
            else:
                view.editor.data = report.data
            view.automatic.clear()
            view.detailed = bool(view.detail_ids and view.detail_ids.intersection(report.data.values))
        view.editor.review = report.review
        view.body.show()
        view.error.text = ''
        view.show_mode()
