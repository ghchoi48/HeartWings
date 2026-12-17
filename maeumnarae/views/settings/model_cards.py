"""AI 설정에서 음성·언어 모델이 함께 쓰는 선택 목록."""

from contextlib import contextmanager
from dataclasses import dataclass

from nicegui import ui


@contextmanager
def acceleration_control(title, choices, current, save, success):
    def change(event):
        nonlocal current
        if event.value == current:
            return
        try:
            save(event.value)
        except (OSError, ValueError):
            event.sender.value = current
            ui.notify('가속 설정을 저장하지 못했습니다. 폴더 권한을 확인해 주세요.', type='negative')
            return
        current = event.value
        ui.notify(success, type='positive')

    with ui.column().classes('w-full gap-2'):
        ui.label(title).classes('font-semibold text-slate-700')
        ui.radio(choices, value=current, on_change=change).props(f'inline aria-label="{title}"').classes('w-full')
        yield


@dataclass
class ModelCards:
    active: str | None
    ready: dict[str, bool]
    checking: bool
    busy: str | None
    failed: str | None

    @contextmanager
    def grid(self, active_title):
        with ui.row().classes('w-full items-center justify-between gap-3 rounded-xl bg-slate-50 p-4'):
            with ui.column().classes('gap-1'):
                ui.label('현재 선택한 모델').classes('text-xs text-slate-500')
                ui.label(active_title).classes('font-semibold text-slate-800')
            state = ('확인 중' if self.checking else '작업 중' if self.busy == self.active else
                     '사용 준비 완료' if self.ready.get(self.active) else '설치 필요')
            ui.badge(state).props('outline')
        with ui.element('div').classes('grid w-full gap-4').style(
            'grid-template-columns: repeat(auto-fit, minmax(min(100%, 30rem), 1fr))'
        ):
            yield
        ui.label('메모리(RAM)는 프로그램을 실행하는 작업 공간으로, 파일을 저장하는 공간과 다릅니다. '
                 '모든 모델은 별도의 고성능 그래픽카드 없이도 사용할 수 있습니다.').classes('text-sm text-slate-500')

    def card(self, model, title, subtitle, size, description, *, ram_gb, disk_gb, use, remove, unavailable=''):
        selected = self.active == model
        installed = self.ready.get(model, False)
        idle = not self.checking and self.busy is None
        # 설명이 여러 줄이어도 나란히 놓인 카드의 상태, 권장 사양, 버튼을 같은 높이에 맞춘다.
        with ui.element('div').classes(
            'grid row-span-5 grid-rows-subgrid min-w-0 rounded-xl border p-5 gap-3 '
            'tracking-[-0.01em] break-keep ' +
            ('border-primary app-primary-soft' if selected else 'border-slate-200 bg-white')
        ):
            with ui.row().classes('w-full items-center gap-x-3 gap-y-1 mb-0.5'):
                ui.label(title).classes('text-lg font-bold text-slate-800')
                ui.label(subtitle).classes('text-xs text-slate-500')

                async def delete():
                    await remove(model)

                delete_button = ui.button('모델 삭제', icon='delete_outline', color='negative',
                                          on_click=delete).props('flat dense').classes('ml-auto shrink-0')
                # 검증에 실패한 설치 파일도 정리할 수 있어야 한다.
                delete_button.set_enabled(idle)
            ui.label(description).classes('text-sm text-slate-600')
            with ui.row().classes('items-center gap-2 text-sm text-slate-500'):
                ui.icon('storage', size='18px')
                ui.label(size)
                ui.label('· ' + ('확인 중' if self.checking else '설치 완료' if installed else '설치 필요'))
            with ui.column().classes('w-full gap-2 rounded-lg bg-slate-50 p-3 text-sm text-slate-600'):
                ui.label('권장 컴퓨터 환경 · 참고 기준').classes('font-medium text-slate-800')
                ui.label('컴퓨터: 문서 작업과 인터넷을 편하게 쓸 수 있는 일반 노트북·데스크톱' if ram_gb <= 8 else
                         '컴퓨터: 여러 프로그램을 함께 켜도 여유 있는 최근 중급 이상 노트북·데스크톱')
                ui.label(f'메모리(RAM): {ram_gb}GB 이상 권장')
                ui.label(f'설치할 드라이브의 빈 공간: {disk_gb}GB 이상 권장')
            if unavailable:
                ui.label(unavailable).classes('text-sm text-slate-600')
                return
            label = ('작업 중…' if self.busy == model else '다시 시도' if self.failed == model else
                     '사용 중' if selected and installed else '이 모델 사용' if installed else '설치하고 사용')

            async def choose():
                await use(model)

            button = ui.button(label, on_click=choose).classes('w-full')
            if not selected:
                button.props('outline')
            elif installed:
                button.classes('font-semibold')
            button.set_enabled(idle and (self.failed == model or not (selected and installed)))
            if self.busy == model:
                button.props('loading')


@contextmanager
def model_information():
    with ui.expansion('모델 정보 및 이용 조건', icon='info_outline').classes(
        'w-full rounded-xl border border-slate-200'
    ):
        with ui.column().classes('gap-3 p-2 text-sm text-slate-600'):
            yield


def repair_button(on_click, *, enabled):
    ui.label('설치 파일에 문제가 있다면 현재 선택한 모델의 파일을 검사하고 필요한 파일만 다시 받습니다.')
    ui.button('설치 파일 검사·복구', icon='build', on_click=on_click).props('flat').set_enabled(enabled)
