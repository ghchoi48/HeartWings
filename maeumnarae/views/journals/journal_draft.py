"""일지 본문 편집기의 로컬 초안 작성과 사용자 검토."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.journals.transcript_repo import TranscriptRepository
from maeumnarae.services.language_models import LanguageModelError, selected_model
from maeumnarae.views.journals.counseling_content import editor_html, editor_text
from maeumnarae.views.shared.local_generation import LocalGeneration


def add_draft_action(editor: ui.editor, kind: str, files):
    """저장 후에도 열려 있는 편집기에서는 클릭 시점의 일지 ID를 사용한다."""
    ui.add_css('''
        .journal-draft-editor .q-editor__toolbar { flex-wrap: wrap; }
        .journal-draft-editor .q-editor__toolbar-group { flex-shrink: 0; }
        .journal-draft-editor .q-editor__toolbar .q-btn { margin-inline: 2px; }
    ''')
    editor.classes('journal-draft-editor')
    editor.props['toolbar'] = [
        ['draft'], ['bold', 'italic', 'underline', 'strike'], ['unordered', 'ordered'], ['indent', 'outdent'],
        ['link'], ['left', 'center', 'right'], ['undo', 'redo'],
    ]
    title = '상담일지 초안 작성' if kind in ('개인상담', '집단상담') else f'{kind} 일지 초안 작성'

    async def start():
        if not button.enabled or not editor.enabled:
            return
        button.disable()
        try:
            await _review(editor, kind, files.repository, title)
        except LanguageModelError as error:
            if not editor.is_deleted:
                ui.notify(str(error), type='warning')
        finally:
            if not button.is_deleted:
                button.enable()

    with editor.add_slot('draft'):
        button = ui.button(icon='auto_awesome', on_click=start).props(f'flat dense size=sm aria-label="{title}"')
        button.tooltip(title)


async def _review(editor, kind, record, title):
    original = editor.value
    owner = record.record_id
    body = editor_text(original)
    if kind == '심리검사':
        if not body:
            raise LanguageModelError('검사 결과 및 소견을 먼저 입력해 주세요.')
        transcripts = []
    else:
        try:
            transcripts = await run.io_bound(TranscriptRepository(record.database).journal_texts, kind, owner)
        except (DatabaseError, ValueError, KeyError, TypeError):
            raise LanguageModelError('연결된 축어록을 읽지 못했습니다. 일지와 축어록을 확인해 주세요.') from None
    if editor.is_deleted or record.database.is_locked or record.record_id != owner:
        return
    if not body and not transcripts:
        raise LanguageModelError('본문을 입력하거나 이 일지에 축어록을 연결해 주세요.')
    model = selected_model()
    if model is None:
        raise LanguageModelError('설정 > AI > 언어 모델(LLM)에서 사용할 모델을 선택해 주세요.')
    sources = [f'본문 {len(body):,}자'] if body else []
    if transcripts:
        sources.append(f'연결된 축어록 {len(transcripts)}건')
    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-2xl gap-4 p-6'):
        ui.label(title).classes('text-xl font-bold text-slate-800')
        ui.label(' · '.join([model, *sources])).classes('text-sm text-slate-600')
        with ui.row().classes('w-full items-center gap-2') as progress:
            ui.spinner(size='1.2rem')
            status = ui.label('모델 준비 중…').props('role=status')
        preview = ui.textarea('초안').props('outlined rows=10 readonly').classes('w-full')
        check = ('검사명과 점수를 원문과 대조하고 AI 해석의 근거를 검토해 주세요.'
                 if kind == '심리검사' else '발언자와 사실관계를 원문과 대조해 주세요.')
        ui.label(f'{check} 본문에 반영한 뒤 일지를 저장해야 기록됩니다.'
                 ).classes('text-sm text-slate-600')
        with ui.row().classes('w-full items-center justify-end gap-2'):
            cancel = ui.button('생성 중지').props('flat')
            with ui.row().classes('gap-2') as actions:
                if body:
                    ui.button('본문 교체', on_click=lambda: dialog.submit('replace')).props('outline')
                ui.button('본문에 추가' if body else '본문에 넣기', on_click=lambda: dialog.submit('append'))
            actions.set_visibility(False)

    def update(stage, text):
        status.text = stage
        preview.value = text

    request = LocalGeneration(dialog, update)

    def stop():
        request.cancel()
        dialog.close()

    cancel.on_click(stop)
    dialog.open()
    try:
        result = await request.run(request.job.draft, model, kind, body, transcripts)
        if dialog.is_deleted or editor.is_deleted or record.database.is_locked:
            return
        preview.value = result
        preview.props(remove='readonly')
        progress.set_visibility(False)
        actions.set_visibility(True)
        cancel.text = '취소'
        action = await dialog
        if not action or editor.is_deleted or record.database.is_locked:
            return
        if not editor.enabled or record.record_id != owner or editor.value != original:
            raise LanguageModelError('일지 내용이 변경되어 초안을 반영하지 않았습니다. 다시 작성해 주세요.')
        if not preview.value.strip():
            raise LanguageModelError('초안이 비어 있어 본문을 변경하지 않았습니다.')
        # 모델의 출력은 HTML로 해석하지 않는다. 원래 본문은 서식을 그대로 보존한다.
        draft = editor_html(preview.value.strip(), 'text')
        value = original + '<br><br>' + draft if body and action == 'append' else draft
        if len(value) > (20000 if kind == '심리검사' else 200000):
            raise LanguageModelError('본문 길이 제한을 초과합니다. 내용을 줄여 주세요.')
        editor.value = value
    except InterruptedError:
        pass
    finally:
        if not dialog.is_deleted:
            dialog.delete()
