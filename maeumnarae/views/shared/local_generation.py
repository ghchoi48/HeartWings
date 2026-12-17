"""NiceGUI 화면을 멈추지 않고 로컬 생성 진행률을 표시한다."""

import asyncio

from maeumnarae.services.language_models import LanguageModelError
from maeumnarae.services.llm import Generation


class LocalGeneration:
    def __init__(self, owner, update):
        loop = asyncio.get_running_loop()

        def publish(stage, text):
            if owner.is_deleted:
                self.cancel()
            elif not self.job.cancelled.is_set():
                update(stage, text)

        self.job = Generation(lambda stage, text: loop.call_soon_threadsafe(publish, stage, text))

    def cancel(self):
        self.job.cancelled.set()

    async def run(self, function, *args):
        try:
            result = await asyncio.to_thread(function, *args)
            if self.job.cancelled.is_set():
                raise InterruptedError
            return result
        except (InterruptedError, LanguageModelError):
            raise
        except Exception:
            # 네이티브 모듈의 오류 메시지에는 사용자 경로나 입력 일부가 포함될 수 있다.
            raise LanguageModelError('생성하지 못했습니다. 여유 메모리와 언어 모델 설치 상태를 확인해 주세요.') from None
        finally:
            self.cancel()
