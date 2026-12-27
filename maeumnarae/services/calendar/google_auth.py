"""열린 운영 DB 세션에서만 사용하는 비동기 구글 계정 서비스."""

import asyncio
from functools import wraps
import os
import re
from threading import Event, Lock
from time import monotonic
from weakref import WeakKeyDictionary

from pydantic import SecretStr

from maeumnarae.core.database import ConflictError, Database, DatabaseError
from maeumnarae.core.google_api_models import GoogleAccount, GoogleApiCalendar
from maeumnarae.repositories.calendar.google_api_repo import GoogleApiRepository
from maeumnarae.services.calendar import _google_oauth as oauth
from maeumnarae.services.calendar._google_oauth import GoogleAuthError

_CHANGED = '연결 정보가 바뀌었습니다. 구글 계정을 다시 확인해 주세요.'
_locks = WeakKeyDictionary()
_guard = Lock()


def _safe(method):
    @wraps(method)
    async def call(*args, **kwargs):
        try:
            return await method(*args, **kwargs)
        except GoogleAuthError:
            raise
        except DatabaseError:
            raise GoogleAuthError(_CHANGED) from None
        except Exception:
            raise GoogleAuthError('구글 계정 연결을 확인할 수 없습니다. 다시 시도해 주세요.') from None
    return call


class GoogleAuthService:
    """같은 NiceGUI 이벤트 루프에서 사용한다. 창을 닫을 때 close()를 호출한다."""

    def __init__(self, database: Database, client_id=None, *, transport=None, session_check=None):
        configured_id = os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_ID', '')
        if client_id is None:
            client_id = configured_id
        if not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com', client_id):
            raise GoogleAuthError('이 앱에 구글 계정 연결 설정이 없습니다.')
        secret = os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_SECRET') if client_id == configured_id else None
        self._client_secret = SecretStr(secret) if secret else None
        try:
            self.repo = GoogleApiRepository(database, client_id, session_check=session_check)
        except DatabaseError:
            raise GoogleAuthError('보안 설정을 마친 뒤 DB를 다시 열어 주세요.') from None
        self._db = database
        self._transport = transport
        self._closed = False

    def close(self):
        self._closed = True
        self._db._google_access_tokens.clear()

    def _check(self):
        if self._closed or self._db.is_locked or self.repo.generation != self._db.session_generation:
            raise GoogleAuthError('구글 계정 연결을 중단했습니다. DB를 다시 열어 주세요.')

    def _lock(self, account):
        key = (self.repo.scope, self.repo.client_id, self.repo.generation, account.id)
        with _guard:
            return _locks.setdefault(self._db._state, {}).setdefault(key, asyncio.Lock())

    async def _local(self, operation, *args, **kwargs):
        # 대기 도중 잠금·취소된 작업은 트랜잭션에 진입하지 않는다.
        cancelled = Event()

        def run():
            with self._db.session_guard():
                self._check()
                if not cancelled.is_set():
                    return operation(*args, **kwargs)

        self._check()
        try:
            result = await asyncio.to_thread(run)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        self._check()
        return result

    async def _request(self, url, **kwargs):
        if url == oauth.TOKEN and self._client_secret:
            kwargs['data'] = dict(kwargs['data'], client_secret=self._client_secret.get_secret_value())
        return await oauth.request(url, check=self._check, transport=self._transport, **kwargs)

    @_safe
    async def accounts(self):
        return await self._local(self.repo.accounts)

    @_safe
    async def check_access(self, account: GoogleAccount, calendar: GoogleApiCalendar | None = None):
        if calendar is None:
            await self._local(self.repo.check_account, account)
        elif type(calendar) is GoogleApiCalendar and calendar.account == account:
            await self._local(self.repo.check_calendar, calendar)
        else:
            raise GoogleAuthError(_CHANGED)

    @_safe
    async def connect(self, label: str, *, previous: GoogleAccount | None = None, timeout=180):
        """한 시도마다 별도 브라우저 승인을 받는다. 취소는 호출한 task.cancel()로 처리한다."""
        if previous is not None:
            await self._local(self.repo.check_account, previous, connected=False)
        else:
            await self.accounts()
        try:
            async with asyncio.timeout(timeout):
                data = await oauth.authorize(self.repo.client_id, self._check)
                self._check()
                data['client_id'] = self.repo.client_id
                start = monotonic()
                payload = await self._request(oauth.TOKEN, data=data)
                access, lifetime, refresh, scopes = oauth.tokens(payload)
                self._check()
                subject = oauth.subject(await self._request(oauth.USER_INFO, access=access))
        except TimeoutError:
            raise GoogleAuthError('로그인 시간이 지났습니다. 다시 연결해 주세요.') from None
        if previous and previous.subject != subject:
            raise GoogleAuthError('처음 연결한 구글 계정으로 다시 로그인해 주세요.')

        def save():
            try:
                account = self.repo.save_account(subject, label.strip(), scopes, refresh, previous=previous)
            except ConflictError:
                if previous is None:
                    raise GoogleAuthError('이미 연결한 구글 계정입니다.') from None
                raise
            self._db._google_access_tokens.pop(previous, None)
            self._db._google_access_tokens[account] = (access, start + lifetime)
            return account

        return await self._local(save)

    @_safe
    async def access_token(self, account: GoogleAccount, *, rejected: SecretStr | None = None) -> SecretStr:
        """만료 1분 전 갱신. 401을 받은 호출자는 거절된 값을 넘겨 한 번만 재시도한다."""
        async with self._lock(account):
            await self._local(self.repo.check_account, account)
            cache = self._db._google_access_tokens
            cached = cache.get(account)
            if cached and cached[1] > monotonic() + 60 and cached[0] != rejected:
                return cached[0]
            cache.pop(account, None)
            if not set(oauth.SCOPES).issubset(account.granted_scopes.split()):
                raise oauth.MissingScope()
            current = await self._local(self.repo.refresh_token, account)
            data = dict(grant_type='refresh_token', client_id=self.repo.client_id,
                        refresh_token=current.get_secret_value().decode('ascii'))
            start = monotonic()
            try:
                payload = await self._request(oauth.TOKEN, data=data)
                access, lifetime, replacement, _ = oauth.tokens(payload, refreshing=True)
            except (oauth.InvalidGrant, oauth.MissingScope):
                await self._local(self.repo.require_reconnect, account)
                raise

            def publish():
                if replacement is not None:
                    self.repo.rotate_refresh_token(account, current, replacement)
                else:
                    self.repo.check_account(account)
                cache[account] = (access, start + lifetime)
                return access

            return await self._local(publish)

    @_safe
    async def disconnect(self, account: GoogleAccount, *, revoke=False):
        """기본 동작은 이 DB에서만 해제한다. 프로젝트 전체 철회는 별도 동의가 필요하다."""
        from maeumnarae.services.calendar.google_sync import cancel_account_sync

        if type(revoke) is not bool:
            raise GoogleAuthError('연결 해제 범위를 확인해 주세요.')
        # 동기화가 접근 값을 갱신하며 계정 잠금을 잡고 있어도 해제가 지연되지 않게 한다.
        await self._local(self.repo.check_account, account, connected=False)
        cancel_account_sync(account)
        async with self._lock(account):
            token = None
            if revoke and account.state == 'connected':
                token = await self._local(self.repo.refresh_token, account)
            await self._local(self.repo.disconnect_account, account)
            self._db._google_access_tokens.pop(account, None)
            cancel_account_sync(account)
            if revoke:
                try:
                    if token is None:
                        raise oauth.InvalidGrant()
                    await self._request(oauth.REVOKE, data={'token': token.get_secret_value().decode('ascii')})
                except GoogleAuthError:
                    raise GoogleAuthError('이 DB의 연결을 해제했습니다. 구글 계정에서도 앱 연결을 해제해 주세요.') from None
