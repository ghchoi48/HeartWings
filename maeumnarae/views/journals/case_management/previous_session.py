"""직전 완료 회기의 읽기 전용 요약과 현재 일지로의 명시적 계획 추가."""

from contextlib import contextmanager

from nicegui import ui

from maeumnarae.views.shared.confirm_dialog import dialog_host

from maeumnarae.services.case_management.goals import EVALUATORS, Observation, brief, card_value, measure
from maeumnarae.views.journals.counseling_content import editor_html, editor_text


@contextmanager
def journal_reader(dialog, heading, when, title, content, content_format, follow_up):
    with dialog, ui.card().style('width: 760px; max-width: 96vw; max-height: 90vh').classes('flex-nowrap'):
        with ui.row().classes('w-full items-center justify-between shrink-0'):
            ui.label(heading + ' · 읽기 전용').classes('text-lg font-bold')
            ui.button('닫기', on_click=dialog.close).props('flat')
        with ui.column().classes('w-full min-h-0 overflow-auto flex-nowrap whitespace-pre-wrap break-all'):
            ui.label(when + ' · ' + title).classes('font-semibold')
            ui.label(editor_text(editor_html(content, content_format)) or '기록된 상담 내용이 없습니다.')
            if follow_up:
                ui.label('후속 조치').classes('font-semibold')
                ui.label(follow_up)
            yield


class PreviousSessionPanel:
    def __init__(self, container, follow_up, current, on_expand):
        self.container, self.follow_up = container, follow_up
        self.current, self.on_expand = current, on_expand
        self.session = self.dialog = self.expansion = None

    def clear(self):
        if self.dialog and not self.dialog.is_deleted:
            self.dialog.delete()
        self.session = self.dialog = self.expansion = None
        self.container.clear()
        self.container.set_visibility(False)

    @property
    def expanded_id(self):
        return self.session.id if self.expansion and self.expansion.value else None

    def render(self, session, recent):
        self.clear()
        if not session:
            return
        self.session = session
        self.container.set_visibility(True)
        self.when = f'{session.starts_at:%Y.%m.%d %H:%M} · {session.number}회기'
        with self.container:
            self.expansion = ui.expansion('지난 상담에서 이어가기', icon='history', caption=self.when,
                                          on_value_change=self.on_expand).classes('w-full')
        with self.expansion, ui.column().classes('w-full px-3 pb-3 gap-2 text-sm break-all'):
            if not session.reviews:
                ui.label('지난 회기에 기록한 상담 목표가 없습니다.')
            points = [Observation(r, session.starts_at, 'completed', session.number) for r in session.reviews]
            if not any(p.is_measured or (p.review.criteria.evaluation == 'legacy' and p.review.notes)
                       for p in points):
                ui.label('지난 회기에는 목표 평가가 없습니다.')
                days = [day for group in recent.values() for _, day, _ in group.values()
                        if day <= session.starts_at.date()]
                if days:
                    ui.label(f'마지막 목표 평가일 · {max(days)}')
            for point in points:
                r = point.review
                ui.separator()
                ui.label(brief(r.criteria.goal, 70)).classes('font-semibold')
                who = EVALUATORS.get(r.evaluator, '평가 주체 미지정')
                result = card_value(r.criteria, r.score) if r.score is not None else brief(point.result)
                ui.label(f'{who} · {result} · {brief(measure(r.criteria), 60)}')
                if r.change:
                    ui.label('주요 변화 · ' + brief(r.change))
                if r.next_plan:
                    ui.label('다음 회기 계획 · ' + brief(r.next_plan))
                    ui.button('후속 조치에 추가', icon='add',
                              on_click=lambda review=r: self.append(session, review)).props('flat dense')
            ui.button('이전 상담일지 보기', icon='description', on_click=lambda: self.open(session)).props('outline dense')

    def append(self, session, review):
        if not self.current() or session is not self.session or not review.next_plan:
            return
        old = self.follow_up.value or ''
        text = f'지난 계획 · {review.criteria.goal}\n{review.next_plan}'
        value = old + ('\n' if old else '') + text
        if old == text or old.endswith('\n' + text):
            return
        if len(value) > 20000:
            ui.notify('후속 조치가 20,000자를 넘어 추가하지 않았습니다.', type='warning')
            return
        self.follow_up.value = value
        ui.notify('현재 일지의 후속 조치에 추가했습니다.', type='positive')

    async def open(self, session):
        if not self.current() or session is not self.session or self.dialog is not None:
            return
        with dialog_host(self.container):
            dialog = self.dialog = ui.dialog()
            with journal_reader(dialog, '이전 상담일지', self.when, session.title, session.content,
                                session.content_format, session.follow_up):
                for review in session.reviews:
                    ui.separator()
                    ui.label(Observation(review, session.starts_at, 'completed', session.number).detail())
            try:
                await dialog
            finally:
                if not dialog.is_deleted:
                    dialog.delete()
                if self.dialog is dialog:
                    self.dialog = None
