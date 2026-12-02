"""축어록에 연결할 일지 선택."""
from datetime import datetime, timedelta, timezone

from nicegui import ui


async def choose_journal_link(options, transcript_title):
    subjects, sessions, cases, current = options
    subject_labels = {'개인상담': '학생', '집단상담': '집단', '특별교육': '학생', '자문': '선생님'}

    def update_form():
        creating = journal.value == 'new'
        case.set_visibility(creating and bool(case.options))
        needs_law = creating and kind.value == '특별교육' and not case.options
        law.set_visibility(needs_law)
        title.set_visibility(creating)
        save.set_enabled(journal.value is not None and (not creating or (
            bool((title.value or '').strip()) and (not case.options or case.value is not None)
            and (not needs_law or law.value is not None))))

    def update_subject():
        entries = {'new': '＋ 새 일지 만들기'}
        if current:
            entries['unlink'] = '연결 해제'
        for row in sessions.get(kind.value, []):
            if row['subject'] == subject.value:
                local = datetime.fromisoformat(row['starts_at']).astimezone(timezone(timedelta(hours=9)))
                entries[row['id']] = f'{local:%Y-%m-%d %H:%M} · {row["title"]} (#{row["id"]})'
        journal.set_options(entries if subject.value is not None else {}, value=None)
        journal.set_enabled(subject.value is not None)
        available = {r['id']: r['title'] for r in cases.get(kind.value, []) if r['student_id'] == subject.value}
        case.set_options(available, value=next(iter(available)) if len(available) == 1 else None)
        law.set_value(None)
        update_form()

    def update_kind():
        subject.set_label(subject_labels.get(kind.value, '대상'))
        subject.set_options(subjects.get(kind.value, {}), value=None)
        subject.set_enabled(kind.value is not None)
        update_subject()

    def submit():
        if journal.value == 'unlink':
            dialog.submit(dict(kind=None, subject=None, journal=None))
            return
        row = next((r for r in sessions[kind.value] if r['id'] == journal.value), None)
        dialog.submit(dict(kind=kind.value, subject=subject.value, journal=row['id'] if row else None,
                           created_at=row['created_at'] if row else None, title=title.value.strip(),
                           case=case.value, law=law.value))

    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
        ui.label('상담 일지 연결').classes('text-xl font-bold')
        kind = ui.toggle(list(subject_labels)).props('aria-label="일지 종류"')
        subject = ui.select({}, label='대상', with_input=True).props('outlined').classes('w-full')
        journal = ui.select({}, label='일지', with_input=True).props('outlined').classes('w-full')
        case = ui.select({}, label='사례', with_input=True).props('outlined').classes('w-full')
        law = ui.select(['학교폭력예방법', '교원지위법'], label='새 특별교육의 관련 법령').props('outlined').classes('w-full')
        title = ui.input('새 일지 제목', value=transcript_title).props('outlined maxlength=200').classes('w-full')
        with ui.row().classes('w-full items-center justify-end'):
            ui.button('취소', on_click=dialog.close).props('flat')
            save = ui.button('저장', on_click=submit)

        kind.on_value_change(update_kind)
        subject.on_value_change(update_subject)
        for field in (journal, case, law, title):
            field.on_value_change(update_form)
        update_kind()
        if current:
            selected_kind, key = current
            row = next(r for r in sessions[selected_kind] if r['id'] == key)
            kind.set_value(selected_kind)
            subject.set_value(row['subject'])
            journal.set_value(key)
    try:
        return await dialog
    finally:
        if not dialog.is_deleted:
            dialog.delete()
