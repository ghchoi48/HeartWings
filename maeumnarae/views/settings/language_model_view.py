"""언어 모델 설치와 설정 화면에서만 유지하는 대화."""

import asyncio
from threading import Event

from nicegui import ui

from maeumnarae.services import language_models as models
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.local_generation import LocalGeneration
from maeumnarae.views.shared.settings_card import settings_card


_DETAILS = {
    models.FAST.name: ('속도 우선', '짧은 질문에 답하거나 간단한 메모를 정리할 때 적합합니다.', '8GB'),
    models.QUALITY.name: ('품질 우선', '여러 발언을 종합해 일지로 정리할 때 권장합니다. 처리 시간이 더 걸립니다.', '16GB'),
}


def build_language_settings():
    active = models.selected_model()
    ready = {}
    checked = checking = False
    busy = None
    cancelled = Event()

    def refresh():
        if status.is_deleted:
            return
        choices.refresh()
        chat.set_model(active, ready.get(active, False), checking or bool(busy))

    def report(stage, fraction):
        if status.is_deleted:
            cancelled.set()
        elif busy:
            progress.value = fraction
            status.text = f'{stage} {fraction:.0%}'

    async def change(name, *, delete=False):
        nonlocal active, busy
        if busy or checking:
            return
        if delete and not await confirm_discard(
                '모델 설치 파일만 삭제합니다. 작성한 일지와 축어록은 유지됩니다.',
                title=f'{name} 모델을 삭제할까요?', confirm_text='모델 삭제', cancel_text='취소'):
            return
        if busy or status.is_deleted:
            return
        busy = name
        cancelled.clear()
        refresh()
        try:
            if delete:
                status.text = '모델 파일 삭제 중…'
                await asyncio.to_thread(models.delete_model, name)
                ready[name] = False
                message = f'{name} 모델을 삭제했습니다.'
            else:
                progress_area.set_visibility(True)
                report('설치 파일 확인 중…', 0)
                loop = asyncio.get_running_loop()
                await asyncio.to_thread(models.install_and_select, name,
                                        lambda *args: loop.call_soon_threadsafe(report, *args), cancelled)
                active = name
                ready[name] = True
                message = f'{name} 모델을 채팅과 일지 초안 작성에 사용합니다.'
        except models.LanguageModelError as error:
            message = str(error)
        except InterruptedError:
            message = '설치를 중지했습니다.'
        except (ValueError, OSError):
            ready[name] = False
            message = ('파일을 삭제하지 못했습니다. 폴더 권한을 확인해 주세요.' if delete else
                       '설치하지 못했습니다. 네트워크와 저장 공간, 폴더 권한을 확인한 뒤 다시 시도해 주세요.')
        finally:
            busy = None
            if not status.is_deleted:
                progress_area.set_visibility(False)
                refresh()
        if not status.is_deleted:
            status.text = message

    def change_thinking(event):
        if event.value == models.thinking_enabled():
            return
        try:
            models.set_thinking(event.value)
        except OSError:
            event.sender.set_value(models.thinking_enabled())
            ui.notify('추론 모드를 저장하지 못했습니다. 폴더 권한을 확인해 주세요.', type='warning')

    async def check(event):
        nonlocal checked, checking
        # 음성 모델만 쓸 때는 언어 모델 폴더를 조회하지 않는다.
        if not event.value or checking or checked:
            return
        checking = True
        try:
            ready.update(await asyncio.to_thread(models.installed_models))
        except OSError:
            if not status.is_deleted:
                status.text = '설치 상태를 확인하지 못했습니다. 설치 파일 검사를 실행해 주세요.'
        finally:
            checked = True
            checking = False
            refresh()

    with settings_card('언어 모델(LLM)', 'psychology', '채팅과 일지 초안 작성에 사용할 모델을 선택합니다.',
                       '설치 후 이 컴퓨터에서 처리합니다. 본문과 축어록은 외부로 보내지 않습니다.',
                       collapsible=True) as model_card:
        @ui.refreshable
        def choices():
            if not checked:
                ui.label('언어 모델 확인 중…').classes('text-sm text-slate-600')
                return
            with ui.element('div').classes('w-full grid gap-4').style(
                'grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr))'
            ):
                for name, model in models.MODELS.items():
                    subtitle, description, memory = _DETAILS[name]
                    installed = ready.get(name)
                    selected = name == active
                    with ui.column().classes(
                        'min-w-0 gap-3 rounded-xl border p-5 break-keep ' +
                        ('app-primary-border app-primary-soft' if selected else 'border-slate-200 bg-white')
                    ):
                        with ui.row().classes('w-full items-center gap-2'):
                            ui.label(name).classes('text-lg font-bold text-slate-800')
                            ui.label(subtitle).classes('text-sm text-slate-600')
                            if selected:
                                ui.badge('현재 선택').props('outline').classes('ml-auto')
                        ui.label(description).classes('grow text-sm text-slate-600')
                        with ui.row().classes('w-full items-center gap-2 text-sm text-slate-600'):
                            ui.icon('storage', size='18px')
                            ui.label(f'약 {model.size / 1e9:.2f}GB · RAM {memory} 이상 권장')
                            ui.label('설치 완료' if installed else '설치 필요').classes('ml-auto')
                        with ui.row().classes('w-full items-center gap-2'):
                            label = ('작업 중…' if busy == name else '설치하고 사용' if not installed else
                                     '사용 중' if selected else '이 모델 사용')
                            button = ui.button(label, on_click=lambda n=name: change(n)).classes('grow')
                            if not selected:
                                button.props('outline')
                            button.set_enabled(not busy and not (selected and installed))
                            if installed:
                                remove = ui.button('모델 삭제', color='negative', icon='delete_outline',
                                                   on_click=lambda n=name: change(n, delete=True)).props('flat')
                                remove.set_enabled(not busy)
            with ui.expansion('모델 정보 및 이용 조건', icon='info_outline').classes(
                'w-full rounded-xl border border-slate-200'
            ):
                with ui.column().classes('gap-2 text-sm text-slate-600'):
                    ui.label('두 모델은 Qwen의 공식 GGUF 파일을 사용합니다. 설치할 때 Apache 2.0 라이선스도 함께 받습니다.')
                    ui.label('CPU에서 실행하며 권장 메모리는 참고 기준입니다. 긴 축어록은 구간별로 요약한 뒤 정리합니다.')
                    for model in models.MODELS.values():
                        ui.link(f'{model.name} {model.quantization} 배포처 및 라이선스',
                                f'{model.source}/tree/{model.revision}', new_tab=True)
                    ui.button('선택한 모델 설치 파일 검사·복구', icon='build',
                              on_click=lambda: change(active)).props('flat').set_enabled(not busy)

        choices()
        with ui.column().classes('w-full gap-1'):
            ui.switch('추론 모드', value=models.thinking_enabled(), on_change=change_thinking)
            ui.label('다음 채팅과 일지 초안부터 적용됩니다. 켜면 답변을 준비하는 시간이 길어질 수 있습니다.'
                     ).classes('text-sm text-slate-600')
        with ui.row().classes('w-full items-center gap-3') as progress_area:
            progress = ui.linear_progress(value=0).classes('grow w-auto')
            ui.button('설치 중지', on_click=cancelled.set).props('flat')
        progress_area.set_visibility(False)
        status = ui.label().classes('text-sm text-slate-600 empty:hidden').props('role=status aria-live=polite')
    chat = _Chat()
    chat.set_model(active, False, True)
    model_card.on_value_change(check)
    chat.card.on_value_change(check)


class _Chat:
    def __init__(self):
        self.history = []
        self.request = None
        # Quasar 말풍선과 꼬리는 글자색(currentColor)을 배경으로 사용한다.
        ui.add_css('''
            .llm-chat .q-message-text--sent { color: color-mix(in srgb, var(--q-primary) 12%, white); }
            .llm-chat .q-message-text--received { color: #f1f5f9; }
            body.body--dark .llm-chat .q-message-text--sent {
                color: color-mix(in srgb, var(--q-primary) 22%, #1e293b);
            }
            body.body--dark .llm-chat .q-message-text--received { color: #334155; }
        ''')
        with settings_card('LLM 채팅', 'forum', '선택한 모델에 질문하거나 문장 정리를 시험해 보세요.',
                           collapsible=True) as self.card:
            with ui.row().classes('w-full items-center justify-between gap-2'):
                self.model = ui.label().classes('font-semibold text-slate-800')
                self.clear = ui.button('대화 지우기', icon='delete_outline', on_click=self.reset).props('flat')
            with ui.scroll_area().classes('w-full h-72 rounded-xl border border-slate-200') as self.area:
                with ui.column().classes('w-full min-w-0 p-4 gap-2'):
                    self.guide = ui.label().classes('text-sm text-slate-600')
                    self.example = ui.button('“서로의 말을 끝까지 들음”을 다듬어 줘.',
                                             icon='edit_note', on_click=self.example_prompt).props(
                        'outline no-caps no-wrap').classes('max-w-full text-left break-keep')
                    self.messages = ui.column().classes('llm-chat w-full min-w-0 gap-2')
            self.status = ui.label().classes('text-sm text-slate-600 empty:hidden').props('role=status')
            with ui.row().classes('w-full items-end gap-3 flex-nowrap'):
                self.question = ui.textarea(placeholder='메시지를 입력하세요').props(
                    'outlined rows=2 maxlength=4000 aria-label="채팅 메시지"').classes('grow min-w-0')
                self.question.on('keydown', self.send, js_handler="""event => {
                    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
                    event.preventDefault();
                    if (!event.repeat) emit();
                }""")
                self.send_button = ui.button('보내기', icon='send', on_click=self.send)
                self.stop = ui.button('중지', icon='stop', on_click=self.cancel).props('outline')
            ui.label('Enter로 전송하고 Shift+Enter로 줄을 바꿉니다. 대화는 파일이나 일지에 저장되지 않습니다.'
                     ).classes('text-xs text-slate-500')

    def set_model(self, name, installed, checking):
        self.model.text = name
        self.available = installed and not checking
        self.guide.text = ('언어 모델 확인 중…' if checking else '위의 언어 모델 카드에서 먼저 모델을 설치해 주세요.'
                           if not installed else '직접 질문하거나 아래 예시를 눌러 시작하세요.')
        self.controls()

    def example_prompt(self):
        self.question.value = self.example.text
        self.question.run_method('focus')

    def controls(self):
        idle = self.request is None
        empty = not list(self.messages)
        self.question.set_enabled(idle and self.available)
        self.send_button.set_enabled(idle and self.available)
        self.send_button.set_visibility(idle)
        self.stop.set_visibility(not idle)
        self.clear.set_enabled(idle and not empty)
        self.guide.set_visibility(empty or not self.available)
        self.example.set_visibility(empty and self.available)

    def reset(self):
        if not self.request:
            self.messages.clear()
            self.history.clear()
            self.question.value = ''
            self.status.text = ''
            self.controls()

    def cancel(self):
        if self.request:
            self.request.cancel()
            self.status.text = '생성을 중지하고 있습니다…'

    async def send(self):
        question = (self.question.value or '').strip()
        if self.request or not self.available or not question:
            return
        model = self.model.text
        self.question.value = ''
        with self.messages:
            with ui.chat_message(name='나', sent=True).classes('w-full'):
                ui.label(question).classes('whitespace-pre-wrap break-all leading-relaxed text-slate-800')
            with ui.chat_message(name=model).classes('w-full'):
                reply = ui.label('모델 준비 중…').classes('whitespace-pre-wrap break-all leading-relaxed text-slate-800')

        def update(stage, text):
            reply.text = text or stage
            self.area.scroll_to(percent=1)

        self.status.text = ''
        self.request = LocalGeneration(reply, update)
        self.controls()
        self.area.scroll_to(percent=1)
        try:
            answer = await self.request.run(self.request.job.chat, model, question, self.history)
            if not reply.is_deleted:
                self.history.append((question, answer))
                reply.text = answer
        except (InterruptedError, models.LanguageModelError) as error:
            if not reply.is_deleted:
                reply.text = '생성을 중지했습니다.' if isinstance(error, InterruptedError) else str(error)
                self.question.value = question
        finally:
            self.request = None
            if not reply.is_deleted:
                self.status.text = ''
                self.controls()
                self.area.scroll_to(percent=1)
                self.question.run_method('focus')
