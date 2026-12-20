"""언어 모델 설치와 설정 화면에서만 유지하는 대화."""

import asyncio
from threading import Event

from nicegui import ui

from maeumnarae.services import language_models as models
from maeumnarae.services import draft_prompts
from maeumnarae.views.settings.model_cards import ModelCards, acceleration_control, model_information, repair_button
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.local_generation import LocalGeneration
from maeumnarae.views.shared.settings_card import settings_card


# 설치 파일을 교체할 공간까지 고려해 모델 크기의 약 두 배를 권장한다.
_DETAILS = {
    models.FAST.name: ('중국 Alibaba, 처리 속도 우선', '짧은 질문에 답하거나 간단한 메모를 정리할 때 적합합니다.', 8, 5),
    models.QUALITY.name: ('중국 Alibaba, 처리 품질 우선', '여러 발언을 종합해 일지로 정리할 때 권장합니다. 처리 시간이 더 걸립니다.', 16, 10),
    models.GEMMA.name: ('미국 Google, 처리 속도 우선', '질문에 답하거나 상담 메모와 축어록을 바탕으로 일지 초안을 작성합니다.', 8, 6),
    models.GEMMA_E4B.name: ('미국 Google, 처리 품질 우선', '채팅과 일지 초안 작성에 사용할 수 있으며 E2B보다 메모리가 더 필요합니다.', 16, 10),
}


def build_language_settings():
    active = models.selected_model()
    ready = {}
    checked = checking = False
    busy = failed = None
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
            status.text = stage
            percentage.text = f'{fraction:.0%}'

    async def change(name, *, delete=False):
        nonlocal active, busy, failed
        if busy or checking:
            return
        if delete and not await confirm_discard(
                '모델 설치 파일만 삭제합니다. 작성한 일지와 축어록은 유지됩니다.',
                title=f'{name} 모델을 삭제할까요?', confirm_text='모델 삭제', cancel_text='취소'):
            return
        if busy or status.is_deleted:
            return
        busy = name
        failed = None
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
            if not delete:
                failed = name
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

    async def remove(name):
        await change(name, delete=True)

    with settings_card('언어 모델(LLM)', 'psychology', '채팅과 일지 초안 작성에 사용할 모델을 선택합니다.',
                       '내 컴퓨터에서 처리', collapsible=True) as model_card:
        with acceleration_control('언어 모델 가속', models.ACCELERATION_CHOICES, models.selected_acceleration(),
                                  models.select_acceleration, '다음 채팅과 일지 초안부터 적용됩니다.'):
            ui.label('자동(권장)은 GPU를 먼저 사용하고, 가속할 수 없으면 CPU로 전환합니다.'
                     ).classes('text-sm text-slate-600')
            ui.label('GPU를 직접 선택하면 가속에 실패했을 때 알려 드립니다. 음성 인식 가속 설정은 그대로 유지됩니다.'
                     ).classes('text-sm text-slate-500')
        with ui.column().classes('w-full gap-2'):
            with ui.row().classes('w-full items-center gap-x-3 gap-y-2'):
                ui.switch('추론 모드', value=models.thinking_enabled(), on_change=change_thinking).classes(
                    'shrink-0 rounded-lg border app-primary-border pl-1 pr-3 font-semibold text-slate-700')
                ui.label('답변 전에 내용을 단계별로 검토해 시간이 더 걸릴 수 있습니다.'
                         ).classes('flex-auto basis-56 text-sm text-slate-600 break-keep')
            ui.label('다음 채팅과 일지 초안부터 적용됩니다.').classes('text-sm text-slate-600')
            ui.label('본문과 축어록은 외부로 보내지 않습니다.').classes('text-sm text-slate-500')

        @ui.refreshable
        def choices():
            if not checked:
                ui.label('언어 모델 확인 중…').classes('text-sm text-slate-600')
                return
            cards = ModelCards(active, ready, checking, busy, failed)
            with cards.grid():
                for name, model in models.MODELS.items():
                    subtitle, description, ram, disk = _DETAILS[name]
                    cards.card(name, name, subtitle, f'약 {model.size / 1e9:.2f}GB', description,
                               ram_gb=ram, disk_gb=disk, use=change, remove=remove)
            ui.label('긴 축어록은 구간별로 요약한 뒤 정리합니다. 초안을 저장하기 전에 원문과 대조해 주세요.'
                     ).classes('text-sm text-slate-500')
            ui.label('위 사양은 여유 있는 사용을 위한 추정 권장 기준입니다. 긴 기록을 정리하거나 여러 프로그램을 함께 사용할 때는 '
                     '더 많은 메모리가 필요할 수 있습니다.').classes('text-xs text-slate-500')
            with model_information():
                ui.label('Qwen3는 Qwen이, Gemma 4 E2B와 E4B는 ggml-org가 배포하는 GGUF 파일을 사용합니다. '
                         '설치할 때 Apache 2.0 라이선스도 함께 받습니다.')
                ui.label('GPU 가속에는 호환되는 실행 모듈과 그래픽 드라이버가 필요합니다. 사용 가능한 메모리가 부족하면 CPU를 선택하세요.')
                if cards.selected:
                    repair_button(lambda: change(active), enabled=not checking and busy is None)
                with ui.column().classes('gap-2'):
                    for model in models.MODELS.values():
                        ui.link(f'{model.name} {model.quantization} 배포처 및 라이선스',
                                f'{model.source}/tree/{model.revision}', new_tab=True)

        choices()
        with ui.column().classes('w-full gap-2') as progress_area:
            percentage = ui.label('0%').classes('text-xs text-slate-500 self-end')
            progress = ui.linear_progress(value=0).classes('w-full')
            ui.button('설치 중지', on_click=cancelled.set).props('flat').classes('self-end')
        progress_area.set_visibility(False)
        status = ui.label().classes('text-sm text-slate-600').props('role=status aria-live=polite')
    chat = _Chat()
    chat.set_model(active, False, True)
    model_card.on_value_change(check)
    chat.card.on_value_change(check)
    _draft_prompt_settings()


def _draft_prompt_settings():
    kind = '개인상담'
    pending = {}

    def switch(event):
        nonlocal kind
        system.value, request.value = pending.get(event.value) or draft_prompts.load(event.value)
        kind = event.value
        status.text = '저장하지 않은 변경 사항이 있습니다.' if kind in pending else ''

    def changed():
        if selector.value != kind:  # 일지 전환 중 필드에 채운 값은 편집으로 처리하지 않는다.
            return
        pending[kind] = system.value, request.value
        status.text = '저장하지 않은 변경 사항이 있습니다.'

    def reset():
        system.value, request.value = draft_prompts.DEFAULTS[kind]
        status.text = '기본값을 불러왔습니다. 적용하려면 저장해 주세요.'

    def save():
        if not system.value.strip() or not request.value.strip():
            ui.notify('작성 지침과 요청 문구를 모두 입력해 주세요.', type='warning')
            return
        try:
            draft_prompts.save(kind, system.value, request.value)
        except (OSError, ValueError):
            ui.notify('프롬프트를 저장하지 못했습니다. 설정 파일과 쓰기 권한을 확인해 주세요.', type='negative')
            return
        pending.pop(kind, None)
        status.text = f'저장했습니다. 다음 {kind} 초안부터 적용됩니다.'

    with settings_card('일지별 초안 프롬프트', 'edit_note',
                       '일지 종류를 선택해 작성 지침과 요청 문구를 각각 저장합니다.', collapsible=True):
        selector = ui.select(list(draft_prompts.DEFAULTS), label='일지 종류', value=kind, on_change=switch)
        selector.props('outlined dense').classes('w-full max-w-xs')
        ui.label('본문과 연결된 축어록이 자동으로 포함됩니다. 심리검사는 ‘검사 결과 및 소견’ 본문만 사용합니다. '
                 '{kind}는 선택한 일지 종류로 바뀝니다.'
                 ).classes('text-sm text-slate-600')
        ui.label('문구는 이 컴퓨터에 저장되므로 학생 이름이나 상담 내용은 입력하지 마세요.'
                 ).classes('text-sm text-slate-500')
        instructions, suffix = draft_prompts.load(kind)
        system = ui.textarea('작성 지침', value=instructions).props('outlined rows=10').classes('w-full')
        request = ui.textarea('자료 뒤에 붙는 요청 문구', value=suffix).props('outlined rows=3').classes('w-full')
        with ui.row().classes('w-full items-center justify-end gap-2'):
            status = ui.label().classes('text-sm text-slate-600 mr-auto').props('role=status')
            ui.button('기본값 불러오기', on_click=reset).props('flat')
            ui.button('프롬프트 저장', on_click=save)
        for field in (system, request):
            field.on_value_change(changed)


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
        self.model.text = name if installed else ('확인 중…' if checking else '선택한 모델 없음')
        self.available = installed and not checking
        self.guide.text = ('언어 모델 확인 중…' if checking else '위의 언어 모델 카드에서 사용할 모델을 선택해 주세요.'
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
                reply = ui.label().classes('whitespace-pre-wrap break-all leading-relaxed text-slate-800 empty:hidden')
                spinner = ui.spinner('dots', size='1.6rem').props('role=status aria-label="답변 생성 중"')

        def update(_stage, text):
            reply.text = text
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
                spinner.delete()
                self.status.text = ''
                self.controls()
                self.area.scroll_to(percent=1)
                self.question.run_method('focus')
