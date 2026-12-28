"""보고서 본문 저장과 독립적인 사례별 추수 상담 관리."""

from datetime import date, datetime
from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST, today_kst
from maeumnarae.repositories.journals.followup_repo import FollowupRepository
from maeumnarae.services.case_management.followups import Appointment, INTERVALS, PlanDetails, STATUSES, quick_date
from maeumnarae.views.journals.journal_defaults import default_duration_minutes
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.time_inputs import parse_time, time_input


def field(control):
    return control.props('outlined dense').classes('w-full min-w-0')


class FollowupDialog:
    def __init__(self, database, case, active):
        self.repo = FollowupRepository(database, case)
        self.active = active
        self.busy = self.changed = False
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().classes('flex-nowrap gap-3 p-4 sm:p-6').style(
                'width: 720px; max-width: 96vw; max-height: 92dvh'):
            with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                ui.label('추수 상담').classes('text-xl font-bold')
                ui.label(case.title).classes('text-sm flex-1 min-w-0 truncate')
                self.exit = ui.button('닫기', on_click=self.close).props('flat dense')
            ui.label('저장하면 이 사례의 로컬 상담 일정에 즉시 반영됩니다. 보고서 본문과 사례 상태는 그대로 유지됩니다.').classes(
                'text-sm text-slate-500')
            self.message = ui.label().props('role=alert').classes('text-negative empty:hidden')
            self.body = ui.column().classes('w-full gap-3 flex-nowrap overflow-y-auto p-1')
            self.footer = ui.row().classes('w-full items-center justify-end gap-2')

    def live(self):
        return self.active() and not self.dialog.is_deleted

    def close(self):
        if self.live() and not self.busy:
            self.dialog.submit(self.changed)

    async def load(self):
        if not self.live() or self.busy:
            return
        self.busy = True
        self.exit.set_visibility(True)
        self.body.clear()
        self.footer.clear()
        self.message.text = ''
        try:
            plans = await run.io_bound(self.repo.plans)
            if not self.live():
                return
            with self.body:
                if not plans:
                    ui.label('등록한 추수 상담이 없습니다.').classes('py-4')
                for item in plans:
                    with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                        journal = item.journal
                        moment = (journal.starts_at.strftime('%Y.%m.%d %H:%M') if journal
                                  else str(item.record.planned_on or '날짜 미정'))
                        ui.badge(STATUSES.get(item.status, '일지 미연결'),
                                 color='primary' if journal and journal.status == 'scheduled' else 'grey')
                        with ui.column().classes('flex-1 min-w-0 gap-1'):
                            ui.label(moment).classes('font-semibold')
                            if journal:
                                ui.label(f'{journal.method or "방법 미입력"} · {journal.duration_minutes}분 · '
                                         f'일지 #{journal.id}').classes('text-sm')
                            if item.record.plan:
                                ui.label(item.record.plan).classes('w-full truncate text-sm')
                        ui.button('삭제', color='negative', on_click=lambda p=item, m=moment: self.delete(p, m)).props(
                            'flat dense')
                        ui.button('수정·결과', on_click=lambda p=item: self.edit(p)).props('flat dense no-wrap')
                    ui.separator()
            with self.footer:
                ui.button('추수 계획 추가', icon='add', on_click=self.edit)
        except (DatabaseError, ValueError):
            if self.live():
                self.message.text = '계획 목록을 불러오지 못했습니다. 사례를 다시 확인하세요.'
        finally:
            self.busy = False

    async def delete(self, item, moment):
        if self.busy or not self.live():
            return
        self.busy = True
        self.message.text = ''
        try:
            message = f'{moment} 추수 상담의 계획, 비고, 결과와 알림을 삭제할까요?'
            if item.journal:
                message += ' 연결된 상담 일지와 일정은 유지됩니다.'
            if not await confirm_discard(message, title='추수 상담 삭제', confirm_text='삭제', cancel_text='취소'):
                return
            if not self.live():
                return
            await run.io_bound(self.repo.delete_followup, item.record.id, item.record.revision)
            self.changed = True
        except DatabaseError as error:
            if self.live():
                self.message.text = str(error)
            return
        finally:
            self.busy = False
        if self.live():
            ui.notify('추수 상담을 삭제했습니다.', type='positive', position='top', timeout=1600)
            await self.load()

    async def edit(self, original=None):
        if self.busy or not self.live():
            return
        self.busy = True
        try:
            candidates = await run.io_bound(self.repo.available)
            duration = await run.io_bound(default_duration_minutes, self.repo.database, fallback=50)
            if not self.live():
                return
            self.original = original
            self.request_key = uuid4()
            self.message.text = ''
            self.exit.set_visibility(False)
            self.body.clear()
            self.footer.clear()
            with self.body:
                self.form(candidates, duration)
            with self.footer:
                ui.button('목록으로', on_click=self.back).props('flat')
                self.save_button = ui.button('일정 저장', icon='save', on_click=self.save)
            self.initial = self.snapshot()
        except DatabaseError as error:
            if self.live():
                self.message.text = str(error)
        finally:
            self.busy = False

    def form(self, candidates, duration):
        record = self.original.record if self.original else None
        journal = self.original.journal if self.original else None
        self.options = {j.id: j for j in candidates} if not journal or journal.status == 'scheduled' else {}
        labels = {0: f'현재 일지 #{journal.id} 수정' if journal else '새 추수 상담 예약'}
        for j in self.options.values():
            labels[j.id] = f'{j.starts_at:%Y.%m.%d %H:%M} · {STATUSES[j.status]} · {j.title} (#{j.id})'
        self.link = field(ui.select(labels, label='일정 등록 또는 기존 상담 일지 연결', value=0))
        self.link.set_visibility(len(labels) > 1)
        note = '선택한 일지의 날짜·방법·상태를 사용합니다.'
        if journal:
            note += ' 현재 예약은 취소하고 기존 일지와 내용을 보존합니다.'
        self.link_note = ui.label(note).classes('text-sm font-medium')
        day = journal.starts_at.date() if journal else record.planned_on if record else None
        method = journal.method if journal else record.method if record else '면담'
        with ui.column().classes('w-full gap-3') as self.timing:
            with ui.row().classes('items-center gap-1'):
                ui.label('오늘 기준').classes('text-sm')
                for code, label in INTERVALS.items():
                    ui.button(label, on_click=lambda k=code: self.quick(k)).props('flat dense')
                ui.button('직접 선택', on_click=lambda: self.day.menu.open()).props('flat dense')
            with ui.element('div').classes('w-full grid grid-cols-1 sm:grid-cols-3 gap-3'):
                self.day = field(ui.date_input('예정일', value=day.isoformat() if day else ''))
                self.clock = field(time_input('시작 시각 (한국)', value=journal.starts_at.time().isoformat()
                                              if journal else '09:00'))
                self.duration = field(ui.number('상담 시간 (분)', value=journal.duration_minutes if journal else duration,
                                                step=1))
            with ui.element('div').classes('w-full grid grid-cols-1 sm:grid-cols-2 gap-3'):
                methods = list(dict.fromkeys(['면담', '전화상담', '사이버상담', '기타', method]))
                self.method = field(ui.select([m for m in methods if m], label='상담 방법', value=method or None,
                                              clearable=True))
                self.status = field(ui.select(STATUSES, label='추수 상담 상태',
                                              value=self.original.status if journal else 'scheduled'))
        self.plan = field(ui.textarea('확인할 내용', value=record.plan if record else '')).props('rows=2 maxlength=20000')
        self.reminder = ui.checkbox('예정일에 앱에서 알림 받기', value=bool(record and record.reminder))
        ui.label('앱 잠금이 풀려 있을 때만 안내합니다. 외부 캘린더와 잠금화면에는 전송하지 않습니다.').classes(
            'text-xs text-slate-500')
        self.notes = field(ui.textarea('비고', value=record.notes if record else '')).props('rows=2 maxlength=20000')
        self.result = field(ui.textarea('추수 상담 결과', value=record.result if record else '')).props('rows=3 maxlength=20000')
        self.link.on_value_change(self.update_link)
        self.update_link()

    def update_link(self):
        self.timing.set_visibility(not self.link.value)
        self.link_note.set_visibility(bool(self.link.value))

    def quick(self, code):
        self.day.value = quick_date(today_kst(), code).isoformat()

    def snapshot(self):
        return tuple(c.value for c in (self.link, self.day, self.clock, self.duration, self.method,
                                       self.status, self.plan, self.reminder, self.notes, self.result))

    async def back(self):
        if self.busy or not self.live():
            return
        self.busy = True
        try:
            if self.initial != self.snapshot() and not await confirm_discard():
                return
        finally:
            self.busy = False
        await self.load()

    async def save(self):
        if self.busy or not self.live() or self.save_button.is_deleted:
            return
        self.message.text = ''
        self.busy = True
        self.body.props('inert')
        self.save_button.disable()
        try:
            details = PlanDetails(plan=self.plan.value or '', reminder=self.reminder.value,
                                  notes=self.notes.value or '', result=self.result.value or '')
            if self.link.value:
                target = self.options[self.link.value]
            else:
                start = datetime.combine(date.fromisoformat(self.day.value), parse_time(self.clock.value), KST)
                if self.original and self.original.journal:
                    previous = self.original.journal.starts_at
                    if start == previous.replace(second=0, microsecond=0):
                        start = previous
                target = Appointment(starts_at=start, duration_minutes=self.duration.value,
                                     status=self.status.value, method=self.method.value or '')
            await run.io_bound(self.repo.save, details, target, request_key=self.request_key, original=self.original)
            self.changed = True
        except (ValueError, TypeError, OverflowError):
            if self.live():
                self.message.text = '예정일, 시각, 상담 시간(1~1440분)과 입력 길이를 확인하세요.'
            return
        except DatabaseError as error:
            if self.live():
                self.message.text = str(error)
            return
        finally:
            self.busy = False
            if self.live():
                self.body.props(remove='inert')
                self.save_button.enable()
        if self.live():
            ui.notify('추수 상담을 저장했습니다.', type='positive', position='top', timeout=1600)
            await self.load()
