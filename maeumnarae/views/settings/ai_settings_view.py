"""로컬 음성 모델 설치와 복구 설정."""

import asyncio

from nicegui import ui

from maeumnarae.services.transcription import (
    MODEL_CHOICES, install_models, model_directory, select_model, selected_model,
)
from maeumnarae.views.shared.settings_card import settings_card


def build_ai_settings() -> None:
    installing = False

    def choose(event):
        try:
            select_model(event.value)
            status.text = f'{MODEL_CHOICES[event.value]} 모델을 다음 변환부터 사용합니다.'
        except OSError:
            status.text = '모델 선택을 저장하지 못했습니다. 폴더 권한을 확인해 주세요.'
            selector.set_value(selected_model())

    def show_progress(stage, fraction):
        if not status.is_deleted:
            status.text = stage
            progress.value = fraction

    async def install():
        nonlocal installing
        if installing:
            return
        installing = True
        button.disable()
        selector.disable()
        model = selector.value
        loop = asyncio.get_running_loop()
        status.text = '모델 배포처에서 다운로드 및 검증 중…'
        try:
            await asyncio.to_thread(
                install_models, model_directory(),
                lambda stage, fraction: loop.call_soon_threadsafe(show_progress, stage, fraction), model)
            if not status.is_deleted:
                progress.value = 1
                status.text = f'{MODEL_CHOICES[model]} 설치가 완료되었습니다. 녹음 축어록에서 변환할 수 있습니다.'
        except Exception:
            if not status.is_deleted:
                status.text = '설치 실패. 네트워크와 저장 공간을 확인한 후 다시 시도해 주세요.'
        finally:
            installing = False
            if not button.is_deleted:
                button.enable()
                selector.enable()

    with settings_card('음성 모델', 'graphic_eq',
                       '녹음 축어록의 한국어 음성 인식과 화자 분리에 사용할 모델을 설치합니다.'):
        selector = ui.select(MODEL_CHOICES, value=selected_model(), label='음성 인식 모델',
                             on_change=choose).props('outlined').classes('w-full')
        ui.label('선택은 자동 저장되며 다음 녹음 변환부터 적용됩니다. 설치 후 오프라인으로 변환할 수 있습니다.')
        ui.label('SenseVoice 약 274MB · Whisper Large-v3 Turbo INT8 약 1.04GB + 공용 화자 분리 모델 약 34MB')
        ui.label('Whisper는 CPU에서 실행하며, 녹음 길이와 컴퓨터 성능에 따라 변환 시간이 길어질 수 있습니다.')
        with ui.row().classes('gap-4'):
            for title, url in [
                ('SenseVoice 이용 조건', 'https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE'),
                ('Whisper 이용 조건', 'https://github.com/openai/whisper/blob/main/LICENSE'),
                ('Whisper Turbo 모델 배포처', 'https://huggingface.co/csukuangfj/sherpa-onnx-whisper-turbo'),
                ('pyannote segmentation 이용 조건', 'https://huggingface.co/pyannote/segmentation-3.0'),
                ('CAM++ 모델 안내', 'https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common'),
            ]:
                ui.link(title, url, new_tab=True)
        button = ui.button('선택한 모델 다운로드 · 복구', icon='download', on_click=install)
        progress = ui.linear_progress(value=0).classes('w-full')
        status = ui.label().props('role=status aria-live=polite')
