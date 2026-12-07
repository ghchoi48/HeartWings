"""다운로드 응답이 끝나면 임시 사본과 일회용 경로를 정리한다."""
from uuid import uuid4

from fastapi import HTTPException
from starlette.responses import FileResponse
from nicegui import app, ui


def deliver_backup(workspace, path, filename):
    url = f'/_backup-file/{uuid4().hex}'
    active = False
    disposed = False

    def dispose():
        nonlocal disposed
        disposed = True
        app.remove_route(url)
        if not active:
            workspace.close()

    class Response(FileResponse):
        async def __call__(self, scope, receive, send):
            nonlocal active
            try:
                await super().__call__(scope, receive, send)
            finally:
                active = False
                dispose()

    @app.get(url, include_in_schema=False)
    async def download():
        nonlocal active
        if disposed or active:
            raise HTTPException(410, '다운로드가 만료되었습니다. 다시 내보내 주세요.')
        active = True
        app.remove_route(url)
        return Response(path, filename=filename, media_type='application/octet-stream')

    ui.context.client.on_delete(dispose)
    ui.timer(900, dispose, once=True)
    ui.download.from_url(url, filename=filename)
