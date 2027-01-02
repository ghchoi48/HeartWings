"""세 보고서가 공유하는 로컬 초안의 자료 선택, 원문 대조와 명시적 반영."""

from typing import NamedTuple

from nicegui import run, ui

from maeumnarae.core.dates import KST
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_ai_repo import CaseAIRepository
from maeumnarae.services.case_management.report_ai import (
    CATEGORIES, MAX_SOURCES, REPORTS, Proposal, Suggestion, Target, generate,
)
from maeumnarae.services.case_management.writing_tasks import EDIT, FOCUS, RECENT, REQUIRED, TASKS, Writing
from maeumnarae.services.language_models import LanguageModelError
from maeumnarae.views.journals.case_management.references import PAGE_SIZE, appended_text
from maeumnarae.views.shared.local_generation import LocalGeneration

_CHANGED = '대상이나 자료가 변경되었습니다. 기록을 다시 확인해 주세요.'


def _original(material):
    ui.label(material.text).classes('w-full whitespace-pre-wrap break-words overflow-auto leading-7').style(
        'max-height: 34vh; overflow-wrap: anywhere')


class ReviewRow(NamedTuple):
    card: ui.column
    check: ui.checkbox
    draft: ui.textarea
    dest: ui.select
    replace: ui.checkbox

    def approval(self):
        return self.check.value, self.draft.value, self.dest.value, self.replace.visible and self.replace.value


class ReportAI:
    def __init__(self, view):
        self.view = view
        self.case = view.case
        self.repo = CaseAIRepository(view.cases.database, self.case)
        self.selected = {}
        self.ticket = 0
        self.request = self.result = self.destination = self.previewed = None
        self.applying = False
        self.since = None
        self.rows = []
        self.revision = self.repo.database.shared_write_revision
        targets = {key: label for key, (label, _, _) in view.targets().items()}
        with ui.dialog().props('persistent') as self.dialog, ui.card().classes('p-0 gap-0 flex-nowrap').style(
                'width: 58rem; max-width: 96vw; max-height: 92dvh'):
            with ui.row().classes('w-full items-center px-5 py-4 gap-3'):
                ui.label('로컬 AI 초안').classes('text-xl font-bold')
                ui.label(REPORTS[view.kind]).classes('grow')
            with ui.row().classes('w-full items-center px-5 pb-3 gap-3'):
                self.task = ui.select({'draft': '한 항목 초안', **TASKS[view.kind], **EDIT}, label='작성 지원',
                                      value='draft').props('outlined dense').classes('flex-1 min-w-48')
                default = next(iter(targets)) if len(targets) == 1 else None
                self.target = ui.select(targets, label='* 작성할 항목', value=default).props(
                    'outlined dense').classes('min-w-48 max-w-full')
            ui.separator()
            with ui.column().classes('w-full overflow-auto p-5 gap-3'):
                with ui.column().classes('w-full gap-3') as self.choose:
                    self.tip = ui.label().classes('text-sm')
                    self.focus = ui.textarea('* 탐색 주제 또는 상담자가 작성한 가설').props(
                        'outlined dense autogrow maxlength=2000').classes('w-full')
                    self.hypotheses = ui.row().classes('w-full gap-1')
                    for row in view.hypotheses().values():
                        content = row.inputs['content'].value
                        if content and content.strip():
                            ui.button(row.heading.text + ' 불러오기', on_click=lambda v=content:
                                      self.focus.set_value(v)).props('dense outline')
                    with ui.column().classes('w-full gap-2') as self.edit:
                        self.original = ui.textarea('편집 원문 · 드래그해서 선택').props(
                            'outlined readonly rows=7').classes('w-full')
                        self.original.on('select', self.select_excerpt, js_handler='''e => {
                            const t = e.target; emit(t.value.slice(t.selectionStart, t.selectionEnd))
                        }''')
                        self.excerpt = ui.textarea('* 모델에 제공할 선택 영역').props(
                            'outlined readonly rows=3').classes('w-full')
                        ui.button('항목 전체 선택', on_click=lambda: self.excerpt.set_value(
                            self.original.value)).props('flat dense')
                    self.notice = ui.label('선택한 저장본만 이 PC에서 처리합니다. 비공개 메모, 임시본, 첨부 파일과 녹음은 제외됩니다.').classes('text-sm')
                    with ui.row().classes('w-full items-start gap-5') as self.library:
                        with ui.column().classes('flex-1 min-w-[min(20rem,100%)] gap-2'):
                            self.category = ui.select(CATEGORIES, label='기록 종류', value='journal').props(
                                'outlined dense').classes('w-full')
                            with ui.row().classes('w-full items-center gap-2') as self.search:
                                self.query = ui.input('제목·본문 검색').props('outlined dense maxlength=200').classes(
                                    'grow min-w-32').on('keydown.enter', self.page)
                                ui.button('찾기', on_click=self.page).props('outline')
                            self.records = ui.column().classes('w-full gap-2')
                        self.chosen = ui.column().classes('flex-1 min-w-[min(20rem,100%)] gap-2')
                self.review = ui.row().classes('w-full items-start gap-5')
            ui.separator()
            with ui.row().classes('w-full items-center gap-2 p-4'):
                self.message = ui.label().classes('grow basis-48 text-sm').props('role=status aria-live=polite')
                ui.button('닫기', on_click=self.close).props('flat')
                self.stop = ui.button('생성 중지', icon='stop', on_click=self.cancel).props('outline')
                self.start = ui.button('초안 만들기', on_click=self.create)
                self.back = ui.button('자료 다시 선택', on_click=self.reset).props('flat')
                self.discard = ui.button('전체 폐기', on_click=self.close).props('outline')
                self.add = ui.button('본문에 추가', on_click=self.apply)
            self.task.on_value_change(self.change_task)
            self.focus.on_value_change(self.update)
            self.excerpt.on_value_change(self.update)
            self.category.on_value_change(self.change_category)
            self.target.on_value_change(self.change_target)
            ui.timer(.3, self.watch)
        self.update()

    def select_excerpt(self, event):
        if not self.request and not self.result and isinstance(event.args, str) and event.args in self.original.value:
            self.excerpt.value = event.args

    def change_target(self):
        self.excerpt.value = ''
        target = self.view.targets().get(self.target.value)
        value = (target[1].value or '') if target and self.task.value in EDIT else ''
        self.original.value = editor_text(value) if value and target[2] == 'rich_text' else value
        self.update()

    async def change_task(self):
        if not self.live() or self.request or self.result:
            return
        self.ticket += 1
        ticket = self.ticket
        self.selected.clear()
        self.previewed = self.since = None
        self.records.clear()
        self.query.value = self.focus.value = self.message.text = ''
        task = self.task.value
        self.change_target()
        if task in EDIT:
            return
        if task == 'recent':
            try:
                since = await run.io_bound(self.repo.last_formulation)
            except Exception:
                since = None
            if ticket != self.ticket or not self.live():
                return
            if not since:
                self.message.text = '저장 시점을 확인할 수 없습니다. 사례개념화를 먼저 저장하세요.'
                return
            self.since = since
        keys = (REQUIRED[task],) if task in REQUIRED else RECENT if task == 'recent' else CATEGORIES
        self.category.set_options({k: CATEGORIES[k] for k in keys}, value=next(iter(keys)))
        self.update()
        await self.page()

    def live(self):
        return (not self.dialog.is_deleted and self.dialog.value and self.dialog.client.has_socket_connection
                and self.view.live() and self.view.case == self.case and self.view.student.id == self.repo.student_id)

    def close(self):
        if self.request:
            self.request.cancel()
            self.request = None
        self.selected.clear()
        self.rows.clear()
        self.result = self.destination = self.previewed = self.draft = None
        self.ticket += 1
        if not self.dialog.is_deleted:
            self.dialog.close()

    def cancel(self):
        if self.request:
            self.request.cancel()
            self.request = self.destination = None
            if self.live():
                self.message.text = '생성을 중지했습니다.'
                self.update()

    def reset(self):
        self.result = self.destination = self.draft = None
        self.rows.clear()
        self.discard.text = '전체 폐기'
        self.review.clear()
        self.message.text = ''
        self.update()

    def destination_now(self):
        targets = self.view.targets()
        if self.task.value in EDIT or self.task.value == 'draft':
            if self.target.value not in targets:
                return None
            targets = {self.target.value: targets[self.target.value]}
        return {key: (target, target[1].value) for key, target in targets.items()}

    async def watch(self):
        if not self.live():
            self.close()
            return
        if self.destination and self.destination != self.destination_now():
            self.cancel()
            self.reset()
            self.message.text = _CHANGED
        revision = self.repo.database.shared_write_revision
        if self.revision != revision:
            self.revision = revision
            # 임시저장 등 관련 없는 쓰기는 생성 도중에도 허용한다.
            selected = tuple(self.selected.values())
            preview = self.previewed
            since = self.since
            try:
                await run.io_bound(self.repo.confirm, (*selected, preview) if preview else selected, self.since)
            except Exception:
                if (self.live() and selected == tuple(self.selected.values()) and preview is self.previewed
                        and since == self.since):
                    self.cancel()
                    self.selected.clear()
                    self.reset()
                    if since:
                        await self.change_task()
                    else:
                        await self.page()
                    if self.live():
                        self.message.text = _CHANGED

    def update(self):
        busy = self.request is not None
        review = self.result is not None
        task = self.task.value
        editing = task in EDIT
        single = editing or task == 'draft'
        self.target.set_visibility(single)
        self.task.set_enabled(not busy and not review)
        self.target.set_enabled(not busy and not review)
        self.edit.set_visibility(editing)
        self.focus.set_visibility(task in FOCUS)
        self.hypotheses.set_visibility(task in ('supporting', 'conflicting'))
        self.notice.set_visibility(not editing)
        self.library.set_visibility(not editing and (task != 'recent' or bool(self.since)))
        self.tip.text = {
            'recent': (f'{self.since.astimezone(KST):%Y.%m.%d %H:%M:%S} 마지막 개념화 저장 이후 새로 등록된 기록만 표시합니다.'
                       if self.since else ''),
            'compare': '선택한 일지 중 가장 이른 회기와 가장 최근 회기를 비교합니다.',
            'stt': '동의와 화자를 확인한 뒤 사용할 전사 발화를 하나씩 선택하세요.',
            'five_p': '5P 서식에서는 각 요인에 맞는 칸을 미리 선택합니다.',
        }.get(task, '현재 항목에서 직접 선택한 문장만 이 PC에서 처리합니다.' if editing else '')
        self.tip.set_visibility(bool(self.tip.text))
        self.choose.set_visibility(not review)
        self.choose.props.set_bool('inert', busy)
        self.review.set_visibility(review)
        self.stop.set_visibility(busy)
        self.start.set_visibility(not busy and not review)
        ready = bool(self.excerpt.value.strip()) if editing else bool(self.selected)
        self.start.set_enabled(ready and (not single or bool(self.target.value)) and
                               (task not in FOCUS or bool(self.focus.value.strip())))
        self.discard.set_visibility(review)
        self.add.text = '본문에 추가' if task == 'draft' else '선택 적용'
        self.back.set_visibility(review)
        self.add.set_visibility(review)
        self.chosen.clear()
        if not review:
            with self.chosen:
                ui.label(f'선택한 자료 {len(self.selected)}건').classes('font-semibold')
                if not self.selected:
                    ui.label('목록에서 원문을 확인하고 필요한 기록만 선택하세요.').classes('text-sm')
                for n, (item, material) in enumerate(self.selected.items(), 1):
                    with ui.expansion(f'S{n} · {CATEGORIES[item.source]}', caption=item.title).classes(
                            'w-full app-primary-soft rounded-lg break-all'):
                        _original(material)
                        ui.button('선택 해제', on_click=lambda i=item: self.remove(i)).props('flat dense')

    async def change_category(self):
        self.query.value = ''
        await self.page()

    async def page(self, offset=0):
        if (not self.live() or self.request or self.result or self.task.value in EDIT
                or self.task.value == 'recent' and not self.since):
            return
        self.ticket += 1
        ticket = self.ticket
        self.previewed = None
        category = self.category.value
        self.search.set_visibility(category in ('journal', 'test'))
        self.records.clear()
        with self.records:
            status = ui.label('기록을 찾는 중…').classes('text-sm')
        try:
            items = await run.io_bound(self.repo.candidates, category, query=self.query.value,
                                       offset=offset, limit=PAGE_SIZE + 1, since=self.since)
        except Exception:
            if self.live() and ticket == self.ticket:
                status.text = '기록을 찾지 못했습니다. 자료와 검색어를 확인해 주세요.'
            return
        if not self.live() or ticket != self.ticket:
            return
        status.text = '원문을 확인할 기록을 누르세요.' if items else '해당 기록이 없습니다.'
        with self.records:
            for item in items[:PAGE_SIZE]:
                ui.button(item.title, color=None, on_click=lambda i=item: self.preview(i, offset)).props(
                    'flat no-caps align=left').classes('w-full text-left break-all')
            with ui.row():
                if offset:
                    ui.button('이전', on_click=lambda: self.page(offset - PAGE_SIZE)).props('flat')
                if len(items) > PAGE_SIZE:
                    ui.button('다음', on_click=lambda: self.page(offset + PAGE_SIZE)).props('flat')

    async def preview(self, item, offset):
        if not self.live() or self.request or self.result:
            return
        self.ticket += 1
        ticket = self.ticket
        self.previewed = None
        self.records.clear()
        with self.records:
            ui.button('목록', icon='arrow_back', on_click=lambda: self.page(offset)).props('flat dense')
            ui.label(item.title).classes('font-semibold break-all')
            status = ui.label('원문 확인 중…').classes('text-sm')
        try:
            material = await run.io_bound(self.repo.preview, item)
        except Exception:
            if self.live() and self.ticket == ticket:
                status.text = '내용이 없거나 기록이 변경되었습니다. 목록에서 다시 확인하세요.'
            return
        if not self.live() or ticket != self.ticket:
            return
        self.previewed = material
        status.text = ('녹음 동의와 화자, 발화 내용을 확인한 뒤 선택하세요.' if item.source == 'utterance'
                       else '아래 문구에 개인정보가 있는지 확인하세요.')
        with self.records:
            _original(material)

            async def select():
                if not self.live() or self.ticket != ticket or self.request or self.result:
                    return
                if item not in self.selected and len(self.selected) >= MAX_SOURCES:
                    self.message.text = f'한 번에 {MAX_SOURCES}건까지 선택할 수 있습니다.'
                    return
                self.selected[item] = material
                self.message.text = ''
                self.update()
                await self.page(offset)

            ui.button('이 기록 선택', icon='add', on_click=select).props('outline')

    def remove(self, item):
        if self.live() and not self.request and not self.result:
            self.selected.pop(item, None)
            self.update()

    async def create(self):
        if not self.live() or self.request or self.result or not self.destination_now():
            return
        task = self.task.value
        if not (self.excerpt.value.strip() if task in EDIT else self.selected):
            return
        self.destination = self.destination_now()
        first = next(iter(self.destination.values()))
        target = Target(kind=self.view.kind, label=first[0][0])
        writing = None
        if task != 'draft':
            if task in EDIT:
                (_, _, kind), value = first
                text = editor_text(value) if kind == 'rich_text' else value
                if text != self.original.value or self.excerpt.value not in text:
                    self.destination = None
                    self.change_target()
                    self.message.text = _CHANGED
                    return
            writing = Writing(task, self.focus.value, self.excerpt.value, self.since)
        sources = tuple(self.selected.values())

        def progress(stage, _):
            if self.live() and self.request is request:
                self.message.text = stage

        self.request = request = LocalGeneration(self.dialog, progress)
        self.update()
        self.message.text = '설치한 모델 확인 중…'
        try:
            result = await request.run(generate, self.repo, target, sources, request.job, writing)
            if not self.live() or self.request is not request:
                return
            if (self.destination != self.destination_now() or sources != tuple(self.selected.values())
                    or result.revision != self.repo.database.shared_write_revision):
                self.message.text = _CHANGED
                return
            self.result = result
            self.show_review()
        except (InterruptedError, LanguageModelError) as error:
            if self.live() and self.request is request:
                self.message.text = str(error) if isinstance(error, LanguageModelError) else '생성을 중지했습니다.'
        finally:
            if self.request is request:
                self.request = None
                if self.result is None:
                    self.destination = None
                if self.live():
                    self.update()

    def show_review(self):
        self.message.text = '출처 ID만 검증했습니다. 원문과 의미·화자·수치를 대조하세요. 적용 후 편집기에서 취소할 수 있습니다.'
        result = self.result
        classic = isinstance(result, Proposal)
        items = (Suggestion('', self.target.options[self.target.value], result.answer),) if classic else result.items
        choices = {k: target[0] for k, (target, _) in self.destination.items()}
        single = next(iter(choices)) if len(choices) == 1 else None
        with self.review:
            for item in items:
                with ui.column().classes('w-full gap-3 border rounded-lg p-4') as card:
                    with ui.row().classes('w-full items-center gap-2'):
                        check = ui.checkbox('선택', value=classic)
                        check.set_visibility(not classic)
                        ui.label(item.title).classes('font-semibold break-all grow')
                        if item.basis:
                            ui.badge(item.basis, color='warning' if item.basis == '확인 필요' else 'primary')
                    with ui.row().classes('w-full items-start gap-4'):
                        with ui.column().classes('flex-1 min-w-[min(18rem,100%)] gap-2'):
                            for ref in item.passage.source_ids:
                                source = result.sources[int(ref[1:]) - 1]
                                label = CATEGORIES.get(source.item.source, '편집 중 선택 영역')
                                with ui.expansion(f'{ref} · {label}', caption=source.item.title,
                                                  value=len(items) == 1).classes(
                                        'w-full break-all app-primary-soft rounded-lg'):
                                    _original(source)
                        with ui.column().classes('flex-1 min-w-[min(18rem,100%)] gap-2'):
                            value = item.passage.text
                            if item.basis == '확인 필요' and not value.startswith('확인 필요'):
                                value = '확인 필요 · ' + value
                            elif item.basis == '상담자 해석' and self.task.value not in EDIT:
                                value = '상담자 해석 · ' + value
                            target_id = getattr(self.view, 'roles', {}).get(item.key, item.key)
                            if (len(items) > 1 and target_id not in choices) or self.task.value in ('sessions', 'goals'):
                                value = item.title + ' · ' + value
                            draft = ui.textarea('검토할 초안', value=value).props('outlined autogrow').classes('w-full')
                            key = target_id if target_id in choices else single
                            dest = ui.select(choices, label='* 추가할 항목', value=key).props('outlined dense').classes('w-full')
                            dest.set_enabled(not single)
                            replace = ui.checkbox('선택한 원문만 교체')
                            replace.set_visibility(False)
                            if self.task.value in EDIT:
                                (_, _, kind), original = self.destination[key]
                                if (kind != 'rich_text' and original.find(self.excerpt.value)
                                        == original.rfind(self.excerpt.value) != -1):
                                    replace.set_visibility(True)
                                else:
                                    ui.label('서식 또는 반복된 문장을 보호하기 위해 끝에 추가합니다.').classes('text-sm')
                            row = ReviewRow(card, check, draft, dest, replace)
                            self.rows.append(row)
                            if not classic:
                                ui.button('이 항목 적용', on_click=lambda r=row: self.apply_rows([r])).props('outline dense')
            self.draft = self.rows[0].draft

    async def apply(self):
        await self.apply_rows([row for row in self.rows if row.check.value])

    async def apply_rows(self, rows):
        if not self.live() or not self.result or self.applying or any(row not in self.rows for row in rows):
            return
        if not rows:
            self.message.text = '적용할 항목을 선택하세요.'
            return
        result = self.result
        self.applying = True
        try:
            values = {}
            approved = [row.approval() for row in rows]
            for _, text, key, replace in approved:
                if key not in self.destination or not text.strip():
                    self.message.text = '적용할 문장과 대상 항목을 확인하세요.'
                    return
                (_, _, kind), before = self.destination[key]
                if replace:
                    value = text.strip()
                    if kind == 'text':
                        value = ' '.join(value.splitlines())
                    values[key] = before.replace(self.excerpt.value, value, 1)
                else:
                    values[key] = appended_text(values.get(key, before) or '', kind, text)
            self.review.props.set_bool('inert', True)
            try:
                materials = () if self.task.value in EDIT else result.sources
                revision = await run.io_bound(self.repo.confirm, materials, self.since)
            except Exception:
                revision = None
            if not self.live() or result is not self.result:
                return
            if approved != [row.approval() for row in rows]:
                self.message.text = '검토 문장이나 선택이 변경되었습니다. 내용을 확인하고 다시 적용하세요.'
                return
            if revision != self.repo.database.shared_write_revision or self.destination != self.destination_now():
                self.reset()
                self.message.text = _CHANGED
                return
            try:
                self.view.apply_ai(values)
            except ValueError:
                self.message.text = '항목의 입력 형식과 길이를 확인해 주세요.'
                return
            for row in rows:
                self.rows.remove(row)
                row.card.delete()
            if not self.rows:
                self.close()
            else:
                self.destination = self.destination_now()
                self.discard.text = '나머지 폐기'
                self.message.text = f'{len(rows)}개 적용 · 남은 {len(self.rows)}개를 검토하세요. 정식 저장 전입니다.'
        finally:
            self.applying = False
            if self.live():
                self.review.props.set_bool('inert', False)
