from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree
from zipfile import ZipFile

from maeumnarae.core.live_database import open_live_database
from maeumnarae.core.models import SchoolSettings
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.services.reports.journal_export import ExportOptions, export_journals


class JournalExportTests(TestCase):
    def test_neis_role_after_upgrade_and_settings_change(self):
        path = Path(self.enterContext(TemporaryDirectory())) / 'school.db'
        school = SchoolSettings(counselor_name='담당자', counselor_role='전문상담사')
        db = open_live_database('synthetic password', path, create=True, school=school)
        self.addCleanup(db.lock)
        self.assertEqual(SchoolSettingsRepository(db).get(), school)
        with db.session(write=True) as con:
            con.execute("""INSERT INTO education_events
                (title, category, event_date, created_at, updated_at)
                VALUES ('예시', '교육', '2026-12-01', '2026-12-01', '2026-12-01')""")
            con.execute('ALTER TABLE school_settings DROP COLUMN counselor_role')
            con.execute('PRAGMA user_version=16')
        db.lock()
        db = open_live_database('synthetic password', path)
        self.addCleanup(db.lock)
        repo = SchoolSettingsRepository(db)
        self.assertEqual(repo.get(), SchoolSettings(counselor_name='담당자'))
        for role in ('전문상담교사', '전문상담사'):
            with self.subTest(role=role):
                if role == '전문상담사':
                    repo.save(school)
                result = export_journals(db, ExportOptions())
                with ZipFile(BytesIO(result.content)) as workbook:
                    sheet = ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(sheet.findtext(".//{*}c[@r='O2']/{*}is/{*}t"), role)
