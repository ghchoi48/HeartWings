"""로컬 음성 모델 설치와 복구 설정."""

import asyncio

from nicegui import ui

from maeumnarae.services.transcription import install_models, model_directory
from maeumnarae.views.shared.settings_card import settings_card


def build_ai_settings() -> None:
    installing = False

    async def install():
        nonlocal installing
        if installing:
            return
        installing = True
        button.disable()
        status.text = '공식 배포처에서 모델 다운로드 및 검증 중…'
        try:
            await asyncio.to_thread(install_models, model_directory())
            if not status.is_deleted:
                status.text = '음성 모델 설치가 완료되었습니다. 녹음 축어록에서 변환할 수 있습니다.'
        except Exception:
            if not status.is_deleted:
                status.text = '설치 실패. 네트워크와 저장 공간을 확인한 후 다시 시도해 주세요.'
        finally:
            installing = False
            if not button.is_deleted:
                button.enable()

    with settings_card('음성 모델', 'graphic_eq',
                       '녹음 축어록의 한국어 음성 인식과 화자 분리에 사용할 모델을 설치합니다.'):
        ui.label('최초 설치 시 약 274MB를 다운로드합니다. 설치 후 오프라인으로 변환할 수 있습니다.')
        with ui.row().classes('gap-4'):
            for title, url in [
                ('SenseVoice 이용 조건', 'https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE'),
                ('pyannote segmentation 이용 조건', 'https://huggingface.co/pyannote/segmentation-3.0'),
                ('CAM++ 모델 안내', 'https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common'),
            ]:
                ui.link(title, url, new_tab=True)
        button = ui.button('모델 설치 · 복구', icon='download', on_click=install)
        status = ui.label().props('role=status aria-live=polite')
