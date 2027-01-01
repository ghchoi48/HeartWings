import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from nicegui import ui
from nicegui.testing import user_simulation

from maeumnarae import application
from maeumnarae.core.live_database import open_live_database
from maeumnarae.core.models import SchoolSettings
from maeumnarae.repositories.settings.onboarding_repo import OnboardingRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.views.settings.school_settings_view import build_school_settings
from maeumnarae.views.shell import app_layout, onboarding_view


class SchoolDisplayTests(IsolatedAsyncioTestCase):
    async def test_first_registration_uses_saved_values(self):
        start = Mock()
        view = onboarding_view.OnboardingView(None, start, header=None, keyslots=False)
        view.database = Mock()
        view.show = Mock()
        view.fields = {key: Mock(value=value) for key, value in dict(
            school_level='중학교', school_name='가상중', neis_office_code='B10',
            counselor_name=' 가상교사 ').items()}
        with patch.object(onboarding_view.run, 'io_bound', side_effect=lambda fn, *args: fn(*args)), \
                patch.object(SchoolSettingsRepository, 'save', side_effect=lambda settings: settings), \
                patch.object(OnboardingRepository, 'save'):
            await view.save_school()
            await view.finish()
        start.assert_called_once_with(view.database, '마음나래 · 가상중 Wee클래스', '가상교사')

    async def test_resume_unlock_and_switch_without_settings_load(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        secret = 'synthetic password'
        school = SchoolSettings(school_name='가상기관', school_level='Wee센터',
                                counselor_name='가상교사', neis_api_key='synthetic-key')
        first, second = folder / 'first.db', folder / 'second.db'
        db = open_live_database(secret, first, create=True, school=school, onboarding=True)
        OnboardingRepository(db).save('welcome')
        db.lock()
        open_live_database(secret, second, create=True).lock()
        self.enterContext(patch('maeumnarae.views.shell.update_notification.fetch_update', return_value=None))
        build = self.enterContext(patch.object(app_layout.AppLayout, 'build', autospec=True,
                                              side_effect=app_layout.AppLayout.build))
        reads = self.enterContext(patch.object(SchoolSettingsRepository, 'get', autospec=True,
                                               side_effect=SchoolSettingsRepository.get))
        rendered = asyncio.Event()
        self.enterContext(patch.object(app_layout.HomeView, "render", side_effect=rendered.set))
        for index, path in enumerate((first, first, second)):
            rendered.clear()
            async with user_simulation() as user:
                application.register_page(path)
                client = await user.open('/')
                if index == 1:
                    await user.should_see('가상기관 Wee센터')
                    await user.should_not_see('가상교사')
                if index == 2:
                    await user.should_not_see('새학교 Wee클래스')
                user.find(kind=ui.input, content='DB 비밀번호').type(secret)
                user.find(kind=ui.button, content='DB 열기').click()
                if index == 0:
                    await user.should_see('Welcome!', retries=100)
                    user.find(kind=ui.button, content='시작하기').click()
                await user.should_see('오늘도, 마음을 잇는 시간', retries=100)
                layout = build.call_args.args[0]
                self.assertIsNone(layout.refresh_settings)
                home = layout.home_view
                title = school.header_title if index < 2 else '마음나래 · Wee클래스'
                await user.should_see(title.removeprefix('마음나래 · '))
                await user.should_not_see(title)
                prefix = '가상교사 ' if index < 2 else ''
                self.assertEqual(home.greeting.text, f'{prefix}선생님, {home.welcome_message}')
                await asyncio.wait_for(rendered.wait(), timeout=5)
                with client:
                    await home.load()
                self.assertEqual(reads.call_count, index + 1)
                self.assertFalse(any('synthetic-key' in e.text for e in client.elements.values()
                                     if isinstance(e, ui.label)))
                if index == 1:
                    with client:
                        layout.school_saved('마음나래 · 새학교 Wee클래스', '새교사')
                    await user.should_see('새학교 Wee클래스')
                    await user.should_not_see('마음나래 · 새학교 Wee클래스')
                    self.assertEqual(home.greeting.text, f'새교사 선생님, {home.welcome_message}')
                    client.delete()
                    client = await user.open('/')
                    await user.should_see('마음나래 잠금 해제')
                    await user.should_see('새학교 Wee클래스')
                    await user.should_not_see('새교사')
                client.delete()

    async def test_settings_only_publish_saved_display_values(self):
        repo, changed = Mock(), Mock()
        repo.database.is_locked = False
        repo.get.return_value = SchoolSettings(counselor_name='기존', neis_api_key='synthetic-key')
        repo.save.return_value = SchoolSettings(school_name='가상중', counselor_name='  ',
                                                neis_api_key='synthetic-key')
        async with user_simulation() as user:
            @ui.page('/')
            def page():
                build_school_settings(repo, changed)

            client = await user.open('/')
            await user.should_see('기존')
            changed.assert_not_called()
            user.find(kind=ui.button, content='학교 정보 저장').click()
            await user.should_see('학교 정보를 저장했습니다.')
            changed.assert_called_once_with('마음나래 · 가상중 Wee클래스', '')
            client.delete()
