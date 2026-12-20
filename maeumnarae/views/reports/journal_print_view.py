"""공통 PDF 출력 대화상자와 개별·전체 일지 출력 UI."""
from dataclasses import replace
from datetime import date, datetime
from threading import Event

from nicegui import run, ui

from maeumnarae.core.dates import KST
from maeumnarae.repositories.reports.journal_print_repo import JournalPrintRepository
from maeumnarae.repositories.reports.journal_templates_repo import JournalTemplates
from maeumnarae.services.reports.journal_hwpx import TemplateError
from maeumnarae.services.reports.journal_print_models import PrintRequest, KINDS
from maeumnarae.views.journals.attachment_preview import DocumentPreview
from maeumnarae.views.reports.journal_period_inputs import apply_year_options, journal_period_inputs
from maeumnarae.views.shared.settings_card import settings_card

JOURNAL_PDF_VISIBLE = False


def journal_pdf_visible(kind):
    return kind in KINDS or JOURNAL_PDF_VISIBLE


def invalidate_prints(client=None):
    client = client if client is not None else ui.context.client
    client._journal_print_epoch = getattr(client, '_journal_print_epoch', 0) + 1


def live(element, epoch):
    return (not element.is_deleted and element.client.has_socket_connection and
            getattr(element.client, '_journal_print_epoch', 0) == epoch)


def print_inputs(database, request):
    with database.session_guard():
        snapshot = JournalPrintRepository(database).snapshot(request)
        registered = JournalTemplates(database).list()
        available = {k: registered[k] for k, n in snapshot.counts.items() if n and k in registered}
        return snapshot, available, database.shared_write_revision


async def print_dialog(database, request, anchor, blocked=lambda: False):
    if blocked():
        ui.notify('작성 중인 내용을 저장한 후 PDF를 출력해 주세요.', type='warning')
        return
    epoch = getattr(anchor.client, '_journal_print_epoch', 0)
    generation = database.session_generation
    cancelled = Event()
    snapshot = cached = viewer = None
    cached_revision = None
    busy = False
    registered, selectors = {}, {}

    def valid():
        return (not cancelled.is_set() and live(anchor, epoch) and not database.is_locked
                and database.session_generation == generation)

    def discard():
        nonlocal cached, viewer
        cached = None
        if viewer is not None:
            viewer.close()
            viewer = None

    def close():
        nonlocal snapshot
        cancelled.set()
        snapshot = None
        discard()
        timer.cancel()
        if not dialog.is_deleted:
            dialog.close()
            dialog.delete()

    def watch():
        if not valid():
            close()
        elif cached is not None and cached_revision != database.shared_write_revision:
            discard()
            message.text = '자료가 변경되었습니다. 미리보기를 다시 확인해 주세요.'

    def controls():
        for button in (preview, generate):
            button.set_enabled(not busy and snapshot is not None and bool(snapshot.records))
        mask.set_enabled(not busy)
        for select in selectors.values():
            select.set_enabled(not busy)

    def update_inputs(current, available):
        nonlocal snapshot, registered
        discard()
        previous = {kind: select.value for kind, select in selectors.items()}
        snapshot = current
        selectors.clear()
        choices.clear()
        with choices:
            for kind, count in current.counts.items():
                if not count:
                    continue
                if kind not in available:
                    ui.label(f'{KINDS[kind]} · 기본 서식').classes('text-sm text-slate-600')
                    continue
                info = available[kind]
                default = 'custom' if info.is_default else 'basic'
                selection = previous.get(kind, default) if registered.get(kind) == info else default
                selectors[kind] = ui.select(
                    {'basic': '기본 서식', 'custom': f'사용자 서식 · {info.filename}'},
                    label=KINDS[kind], value=selection, on_change=discard).classes('w-full')
        registered = available
        message.text = counts_text(snapshot)
        controls()

    async def create(action, source=None):
        nonlocal busy, cached, cached_revision, viewer
        is_current = source.alive if source is not None else valid
        if busy or snapshot is None or not is_current():
            return
        if blocked():
            discard()
            message.text = '작성 중인 내용을 먼저 저장해 주세요.'
            return
        busy = True
        controls()
        if source is None:
            message.text = 'PDF를 생성하는 중입니다…'
        try:
            current, available, revision = await run.io_bound(print_inputs, database, request)
            if not is_current():
                return
            if current != snapshot or available != registered:
                update_inputs(current, available)
                message.text = '기록 또는 서식이 변경되었습니다. ' + counts_text(current) + ' 다시 확인해 주세요.'
                return
            selected = {k: available[k] for k, control in selectors.items() if control.value == 'custom'}
            options = replace(request, mask_names=mask.value)
            if cached is None:
                from maeumnarae.services.reports.journal_pdf import build_pdf
                templates = await run.io_bound(JournalTemplates(database).load, selected) if selected else {}
                if not is_current():
                    return
                content = await run.io_bound(build_pdf, current, options, templates, cancelled=cancelled)
                name = (f'마음나래_{request.school_year}학년도_전체일지.pdf' if request.school_year is not None else
                        f'마음나래_{request.start_date}_{request.end_date}_전체일지.pdf' if request.start_date is not None else
                        f'마음나래_{"전체일지" if request.all_records else "일지"}_{datetime.now(KST):%Y%m%d_%H%M%S}.pdf')
            else:
                name, content = cached
            await run.io_bound(check_database, database)
            if not is_current():
                return
            if (revision != database.shared_write_revision or blocked() or options.mask_names != mask.value
                    or set(selected) != {k for k, control in selectors.items() if control.value == 'custom'}):
                discard()
                message.text = '자료가 변경되었습니다. 다시 확인해 주세요.'
                return
            if action == 'preview':
                discard()
                cached = name, content
                cached_revision = revision
                with anchor.client.content:
                    viewer = DocumentPreview(
                        name, lambda: valid() and revision == database.shared_write_revision,
                        on_export=create,
                    )
                message.text = counts_text(current)
                await viewer.load(content)
            elif action == 'print':
                source.print_frame.print_pdf(content)
            else:
                ui.download.content(content, name, media_type='application/pdf')
                message.text = 'PDF 다운로드를 요청했습니다.'
        except TemplateError as error:
            if valid():
                discard()
                message.text = str(error)
        except Exception:
            if valid():
                discard()
                message.text = 'PDF를 만들지 못했습니다. DB 잠금 상태와 선택한 기록, 서식의 표 크기를 확인해 주세요.'
        finally:
            busy = False
            if valid():
                controls()

    with anchor.client.content:
        with ui.dialog() as dialog, ui.card().classes('w-full max-w-xl p-6'):
            ui.label('일지 PDF 출력').classes('text-xl font-bold')
            if request.school_year is not None:
                ui.label(f'{request.school_year}학년도 · {request.bounds[0]}부터 다음 해 2월 말일까지')
            elif request.start_date is not None:
                ui.label(f'{request.start_date} ~ {request.end_date} (시작일·종료일 포함)')
            message = ui.label('일지 건수를 확인하는 중입니다…')
            choices = ui.column().classes('w-full gap-2')
            mask = ui.checkbox('이름 가리기', value=request.mask_names, on_change=discard)
            ui.label('학생 이름 대신 학생 ID를 표시합니다. 본문과 서식에 직접 작성한 이름은 가려지지 않습니다. '
                     '비밀 메모와 첨부파일은 제외됩니다.').classes('text-sm text-slate-500')
            with ui.row().classes('w-full justify-end'):
                ui.button('닫기', on_click=close).props('flat')
                preview = ui.button('미리보기', icon='preview', on_click=lambda: create('preview')).props('outline')
                generate = ui.button('PDF 생성 및 다운로드', icon='picture_as_pdf', on_click=lambda: create('download'))
            controls()
            timer = ui.timer(0.3, watch)
    dialog.on('hide', close)
    dialog.open()
    try:
        current, available, _ = await run.io_bound(print_inputs, database, request)
        if valid():
            update_inputs(current, available)
    except Exception:
        if valid():
            message.text = '일지를 조회하지 못했습니다. 목록을 새로고침하고 다시 시도해 주세요.'
    if not valid():
        close()


def check_database(database):
    with database.session() as connection:
        connection.execute('SELECT 1').fetchone()


def counts_text(snapshot):
    return f'전체 {len(snapshot.records)}건 · ' + ' · '.join(f'{KINDS[k]} {v}건' for k, v in snapshot.counts.items() if v)


class JournalPrintButtons:
    def __init__(self, database, kind, blocked=lambda: False):
        self.database, self.kind, self.blocked = database, kind, blocked
        self.client = ui.context.client
        self.scope = None

    def set_scope(self, scope):
        if scope != self.scope:
            self.scope = scope
            invalidate_prints(self.client)

    def row(self, key):
        with ui.row().classes('items-center').on('click.stop', lambda: None).on('keydown.stop', lambda: None):
            button = ui.button('PDF', icon='picture_as_pdf', on_click=lambda: print_dialog(
                self.database, PrintRequest(refs=((self.kind, key),)), button, self.blocked)).props('flat dense')


def list_print_tools(owner, database, kind, scope):
    if not hasattr(owner, 'pdf_tools'):
        owner.pdf_tools = JournalPrintButtons(database, kind, lambda: owner.editor_open)
    owner.pdf_tools.set_scope(scope)
    return owner.pdf_tools


def editor_print_button(database, kind, entry, blocked):
    if not journal_pdf_visible(kind):
        return None
    async def clicked():
        record = entry()
        if record is None:
            ui.notify('일지를 먼저 저장해 주세요.', type='warning')
            return
        await print_dialog(database, PrintRequest(refs=((kind, record.id),)), button, blocked)
    button = ui.button('PDF 출력', icon='picture_as_pdf', on_click=clicked).props('outline')
    button.set_enabled(entry() is not None)
    def refresh():
        if button.is_deleted:
            timer.deactivate()
        else:
            button.set_enabled(entry() is not None)
    timer = ui.timer(0.5, refresh)
    return button


def build_all_print(database):
    with settings_card('모든 일지 PDF 내보내기', 'picture_as_pdf',
                       '선택한 기간의 개인상담·집단상담·특별교육·자문·심리검사·교육/행사 일지를 PDF 한 파일로 내보냅니다.', collapsible=True):
        period, year, start, end, status = journal_period_inputs(start_label='시작일', end_label='종료일')
        preparing = False

        async def prepare():
            nonlocal preparing
            try:
                options = dict(statuses=('completed',) if status.value == 'completed' else ('completed', 'scheduled'))
                if period.value == 'year':
                    if year.value not in year.options:
                        raise ValueError()
                    request = PrintRequest(school_year=int(year.value), **options)
                elif period.value == 'custom':
                    request = PrintRequest(start_date=date.fromisoformat(start.value or ''),
                                           end_date=date.fromisoformat(end.value or ''), **options)
                else:
                    raise ValueError()
                request.validate()
            except (ValueError, TypeError, OverflowError):
                ui.notify('학년도 또는 시작일·종료일을 확인해 주세요. 시작일은 종료일보다 늦을 수 없습니다.', type='warning')
                return
            preparing = True
            button.disable()
            try:
                await print_dialog(database, request, button)
            finally:
                preparing = False
                if not button.is_deleted:
                    update_controls()

        button = ui.button('모든 일지 PDF 내보내기', icon='picture_as_pdf', on_click=prepare)
        message = ui.label().classes('text-sm text-slate-600 empty:hidden')

        def update_controls():
            year.set_enabled(period.value == 'year' and bool(year.options))
            start.set_enabled(period.value == 'custom')
            end.set_enabled(period.value == 'custom')
            button.set_enabled(not preparing and (period.value == 'custom' or year.value is not None))

        def apply_school_years(years: list[int] | None):
            if preparing or year.is_deleted:
                return
            apply_year_options(year, message, years)
            update_controls()

        period.on_value_change(update_controls)
        year.on_value_change(update_controls)
        update_controls()
    return apply_school_years
