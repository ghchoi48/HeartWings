"""로컬 음성·언어 모델 관리와 채팅."""

import asyncio

from nicegui import ui

from maeumnarae.services.transcription import (
    ACCELERATION_CHOICES, COHERE, COHERE_NANO, COHERE_REVISIONS, COHERE_UNAVAILABLE, GPU_BACKENDS,
    LEGACY_MODELS, MODEL_CHOICES, delete_model, installed_models, install_models,
    model_directory, select_acceleration, select_model, selected_acceleration, selected_model,
)
from maeumnarae.views.settings.language_model_view import build_language_settings
from maeumnarae.views.settings.model_cards import ModelCards, acceleration_control, model_information, repair_button
from maeumnarae.views.shared.settings_card import settings_card


_MODEL_DETAILS = {
    COHERE_NANO: ('처리 속도 우선', '약 512MB', '머뭇거림과 반복을 살리면서 설치 용량과 처리 부담을 줄인 모델입니다.'),
    COHERE: ('처리 품질 우선', '약 2.15GB', '말을 머뭇거리거나 반복한 부분까지 기록합니다. 받아쓰기 품질을 우선할 때 선택하세요.'),
    'sensevoice': ('속도 우선', '약 240MB', '변환 속도를 우선할 때 선택하세요. 설치 용량도 작아 컴퓨터의 부담이 적습니다.'),
    'whisper-turbo': ('품질 우선', '약 1.04GB', '시간이 더 걸리더라도 받아쓰기 품질을 우선할 때 선택하세요.'),
}

# 여유 있는 사용을 위한 권장 메모리와 드라이브 빈 공간(GB).
_MODEL_RECOMMENDATIONS = {
    'sensevoice': (8, 1),
    'whisper-turbo': (16, 3),
    COHERE: (16, 5),
    COHERE_NANO: (8, 2),
}


def _acceleration_control() -> None:
    with acceleration_control('음성 인식 가속', ACCELERATION_CHOICES, selected_acceleration(),
                              select_acceleration, '다음 녹음 변환부터 적용됩니다.'):
        backends = ' → '.join(GPU_BACKENDS.values())
        if backends:
            ui.label(f'자동(권장)은 GPU 가속({backends})을 먼저 시도하고, 사용할 수 없으면 CPU로 전환합니다.'
                    ).classes('text-sm text-slate-600')
            ui.label('GPU를 직접 선택하면 가속에 실패했을 때 알려 드립니다. 변환이 느리면 CPU를 선택해 보세요.'
                    ).classes('text-sm text-slate-500')


def build_ai_settings() -> None:
    active = None
    ready = {}
    checking = True
    busy = None
    failed = None

    def show_progress(stage, fraction):
        if not status.is_deleted:
            status.text = stage
            progress.value = fraction
            percentage.text = f'{fraction:.0%}'

    async def use_model(model, *, repair=False):
        nonlocal active, busy, failed
        if busy or checking:
            return
        busy = model
        failed = None
        models.refresh()
        progress_area.set_visibility(True)
        show_progress('설치 파일 확인 중…', 0)
        loop = asyncio.get_running_loop()
        try:
            if model not in LEGACY_MODELS:
                await asyncio.to_thread(
                    install_models, model_directory(),
                    lambda stage, fraction: loop.call_soon_threadsafe(show_progress, stage, fraction), model)
                ready[model] = True
            if not repair:
                await asyncio.to_thread(select_model, model)
                active = model
            if not status.is_deleted:
                status.text = ('설치 파일 확인·복구가 완료되었습니다.' if repair else
                               f'{MODEL_CHOICES[model]} 사용 준비 완료. 다음 녹음 변환부터 적용됩니다.')
        except Exception as error:
            failed = model
            if model in LEGACY_MODELS and isinstance(error, ValueError):
                ready[model] = False
                if not status.is_deleted:
                    status.text = '설치 파일을 확인할 수 없습니다. 다른 음성 모델을 선택해 주세요.'
            elif not status.is_deleted:
                status.text = '완료하지 못했습니다. 네트워크, 저장 공간과 폴더 권한을 확인한 후 다시 시도해 주세요.'
        finally:
            busy = None
            if not status.is_deleted:
                progress_area.set_visibility(False)
                models.refresh()

    async def remove_model(model):
        nonlocal active, busy, failed
        if busy or checking:
            return
        with ui.dialog() as dialog, ui.card().classes('w-full max-w-md p-6 gap-4'):
            ui.label(f'{MODEL_CHOICES[model]} 모델을 삭제할까요?').classes('text-lg font-semibold')
            ui.label('이 모델의 설치 파일만 삭제합니다. 공용 화자 분리 모델과 녹음·축어록은 유지됩니다.').classes('text-sm text-slate-600')
            if model in LEGACY_MODELS:
                ui.label('삭제하면 목록에서 사라지며 다시 설치할 수 없습니다.').classes('text-sm text-slate-600')
            elif model == active:
                ui.label('현재 선택한 모델입니다. 다음 변환 전에 AI 탭에서 모델을 다시 설치해 주세요.').classes('text-sm text-slate-600')
            with ui.row().classes('w-full justify-end gap-2'):
                ui.button('취소', on_click=lambda: dialog.submit(False)).props('flat')
                ui.button('삭제', color='negative', on_click=lambda: dialog.submit(True))
        confirmed = await dialog
        dialog.delete()
        if not confirmed or busy or checking or status.is_deleted:
            return
        busy = model
        failed = None
        models.refresh()
        status.text = '모델 파일 삭제 중…'
        try:
            await asyncio.to_thread(delete_model, model_directory(), model)
            ready[model] = False
            if not status.is_deleted:
                status.text = ('모델을 삭제했습니다.' if model in LEGACY_MODELS else
                               f'{MODEL_CHOICES[model]} 모델을 삭제했습니다. 필요할 때 다시 설치할 수 있습니다.')
        except OSError:
            # A deletion can fail after some files have already been removed.
            try:
                ready.update(await asyncio.to_thread(installed_models, model_directory()))
            except OSError:
                ready.pop(model, None)
            if not status.is_deleted:
                status.text = '일부 파일을 삭제하지 못했습니다. 진행 중인 음성 변환을 마치고 폴더 권한을 확인한 뒤 다시 시도해 주세요.'
        finally:
            busy = None
            if active in LEGACY_MODELS and not ready.get(active):
                active = selected_model(ready)
            if not status.is_deleted:
                models.refresh()

    async def check_installation():
        nonlocal active, checking
        try:
            ready.update(await asyncio.to_thread(installed_models, model_directory()))
        except OSError:
            if not status.is_deleted:
                status.text = '설치 상태를 확인하지 못했습니다. 설치 파일 검사·복구를 실행해 주세요.'
        finally:
            active = selected_model(ready)
            checking = False
            if not status.is_deleted:
                models.refresh()

    with settings_card('음성 모델', 'graphic_eq',
                       '녹음을 텍스트로 변환하고 화자를 구분합니다.', '내 컴퓨터에서 처리', collapsible=True):
        _acceleration_control()

        @ui.refreshable
        def models():
            cards = ModelCards(active, ready, checking, busy, failed)
            with cards.grid(MODEL_CHOICES.get(active, '—')):
                for model, (subtitle, size, description) in _MODEL_DETAILS.items():
                    if model in LEGACY_MODELS and not ready.get(model):
                        continue
                    ram, disk = _MODEL_RECOMMENDATIONS[model]
                    cards.card(model, MODEL_CHOICES[model], subtitle, size, description,
                               ram_gb=ram, disk_gb=disk, use=use_model, remove=remove_model,
                               unavailable=COHERE_UNAVAILABLE if model in COHERE_REVISIONS else '')
            ui.label('사용자의 컴퓨터 성능, 음성 모델의 성능에 따라 녹음 파일의 텍스트 변환 기능의 품질이 달라질 수 있습니다.'
                    ).classes('text-sm text-slate-500')
            ui.label('위 사양은 여유 있는 사용을 위한 추정 권장 기준입니다. 긴 녹음이나 여러 프로그램을 함께 사용할 때는 '
                     '더 많은 메모리가 필요할 수 있습니다. 속도와 받아쓰기 품질은 컴퓨터 성능, 소음, 말하는 방식에 따라 달라집니다.').classes('text-xs text-slate-500')
            with model_information():
                ui.label('화자 분리 모델 약 34MB는 처음 한 번만 설치하며 모든 음성 모델이 함께 사용합니다.')
                ui.label('가속 설정은 모든 모델에 적용됩니다. 화자 분리와 일부 음성 인식 연산은 CPU에서 처리합니다.')
                ui.label('Cohere 모델은 커뮤니티에서 ONNX 형식으로 변환한 파일을 사용합니다. 녹음은 이 컴퓨터에서만 처리합니다.')
                if 'vulkan' in GPU_BACKENDS:
                    ui.label('Vulkan 가속에는 호환 그래픽 드라이버가 필요합니다. 그래픽 드라이버에는 제조사의 이용 조건이 적용됩니다.')
                    ui.link('ONNX Runtime WebGPU 실행 모듈 안내',
                            'https://onnxruntime.ai/docs/execution-providers/WebGPU-ExecutionProvider.html', new_tab=True)
                if active not in LEGACY_MODELS:
                    async def repair():
                        await use_model(active, repair=True)

                    repair_button(repair, enabled=not checking and busy is None and
                                  not (active in COHERE_REVISIONS and COHERE_UNAVAILABLE))
                with ui.column().classes('gap-2'):
                    if ready.get('sensevoice'):
                        ui.link('SenseVoice 이용 조건', 'https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE',
                                new_tab=True)
                    if ready.get('whisper-turbo'):
                        ui.link('Whisper 이용 조건', 'https://github.com/openai/whisper/blob/main/LICENSE', new_tab=True)
                        ui.link('Whisper Turbo 모델 배포처', 'https://huggingface.co/csukuangfj/sherpa-onnx-whisper-turbo',
                                new_tab=True)
                    for title, url in [
                        ('pyannote segmentation 이용 조건', 'https://huggingface.co/pyannote/segmentation-3.0'),
                        ('CAM++ 모델 안내', 'https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common'),
                    ]:
                        ui.link(title, url, new_tab=True)
                    for model, revision in COHERE_REVISIONS.items():
                        title = MODEL_CHOICES[model]
                        ui.link(f'{title} 원본 및 이용 조건', f'https://huggingface.co/CohereLabs/{model}', new_tab=True)
                        ui.link(f'{title} ONNX 모델 배포처',
                                f'https://huggingface.co/sakurasui/{model}-sherpa-onnx-int8/tree/{revision}', new_tab=True)

        models()
        with ui.column().classes('w-full gap-2') as progress_area:
            percentage = ui.label('0%').classes('text-xs text-slate-500 self-end')
            progress = ui.linear_progress(value=0).classes('w-full')
        progress_area.set_visibility(False)
        status = ui.label().classes('text-sm text-slate-600').props('role=status aria-live=polite')
        ui.timer(0.1, check_installation, once=True)

    build_language_settings()
