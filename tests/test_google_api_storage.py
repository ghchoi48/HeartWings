"""2단계 구글 전용 저장소 검사. 임시 SQLCipher 파일과 합성 자료만 사용한다."""

import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import SecretBytes, ValidationError

from maeumnarae.core import backup_keys, database as schema, key_rotation, live_database as live
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.google_api_models import GoogleCalendarInput, GoogleEventInput, GoogleSplit
from maeumnarae.core.google_api_schema import GOOGLE_API_SCHEMA, GOOGLE_API_TABLES, SPLIT_SCHEMA, valid_google_api_schema
from maeumnarae.repositories.calendar.google_api_repo import GoogleApiRepository
from maeumnarae.services.data_management import (
    automatic_backup, backup_files, database_maintenance as maintenance, external_backup, independent_backup,
    partial_backup, partial_backup_files, restore_source,
)
from maeumnarae.services.data_management.backup_io import BackupOperation
from tests.test_case_management import DatabaseTest, PASSWORD, seed, snapshot

LOCAL = ('calendars', 'calendar_events', 'google_calendar_subscriptions')
TOKEN = SecretBytes(b'private-refresh-marker')
CLIENT = 'private-client-marker'
CALENDAR = GoogleCalendarInput(remote_id='shared', name='동명', color='#123456', time_zone='Asia/Seoul',
                               access_role='owner')
EVENT = GoogleEventInput(remote_event_id='same', etag='"e1"', start_value='2026-04-01T08:00:00+09:00',
                         end_value='2026-04-01T09:00:00+09:00', start_zone='Asia/Seoul', end_zone='Asia/Seoul',
                         summary='private-event-marker', can_edit=True)


def local_data(db):
    with db.session(write=True) as con:
        con.execute("INSERT INTO calendars(name,color,source) VALUES('동명','#123456','custom')")
        con.execute("""INSERT INTO calendar_events(calendar_id,title,starts_at,duration_minutes,created_at,updated_at)
                       VALUES(2,'local-marker','2026-04-01T08:00:00+09:00',60,'2026-03-01','2026-03-01')""")
        con.execute("""INSERT INTO google_calendar_subscriptions(name,color,url,ics)
                       VALUES('동명','#123456','https://example.invalid/ics',?)""", (b'ics-marker',))
    return snapshot(db, LOCAL)


def connected(db):
    repo = GoogleApiRepository(db, CLIENT)
    account = repo.save_account('private-subject-marker', 'private-label-marker', 'scope', TOKEN)
    calendar = repo.save_calendar(account, CALENDAR)
    return repo, repo.commit_sync(calendar, [EVENT], full=True, next_token='private-sync-marker', query_version=1)


class MigrationTests(DatabaseTest):
    def test_v13_upgrade_preserves_account_calendar_cache_and_local_data(self):
        old_schema = tuple(sql for sql in GOOGLE_API_SCHEMA if sql != SPLIT_SCHEMA)
        with patch.multiple(schema, SCHEMA_VERSION=13, GOOGLE_API_SCHEMA=old_schema), patch.object(live, 'SCHEMA_VERSION', 13):
            db = self.open()
            before = local_data(db)
            connected(db)
            tables = [name for name in GOOGLE_API_TABLES if name != 'google_api_splits']
            api = snapshot(db, tables)
            db.lock()
        db = self.open(create=False)
        self.integrity(db)
        self.assertEqual(snapshot(db, tables), api)
        self.assertEqual(snapshot(db, LOCAL), before)
        self.assertFalse(snapshot(db, ['google_api_splits'])['google_api_splits'])

    def v12(self, name, legacy):
        with patch.multiple(schema, SCHEMA_VERSION=12, GOOGLE_API_SCHEMA=()), patch.object(live, 'SCHEMA_VERSION', 12):
            db = self.open(name, legacy=legacy)
            seed(db)
            local_data(db)
            with db.session() as con:
                self.assertFalse(valid_google_api_schema(con))
            return db, snapshot(db), snapshot(db, LOCAL)

    def test_new_v12_upgrade_and_repeat(self):
        fresh = self.open()
        with fresh.session() as con:
            self.assertTrue(valid_google_api_schema(con))
        for legacy in (False, True):
            name = f'v12-{legacy}'
            old, before, local = self.v12(name, legacy)
            binding = old.binding_id
            old.lock()
            db = self.open(name, create=False, legacy=legacy)
            self.assertEqual(db.binding_id, binding)
            self.assertFalse(any(snapshot(db, GOOGLE_API_TABLES).values()))
            if legacy:
                with self.assertRaises(DatabaseError):
                    GoogleApiRepository(db, CLIENT)
            else:
                connected(db)
            api = snapshot(db, GOOGLE_API_TABLES)
            db.initialize()
            db.initialize()
            self.integrity(db)
            self.assertEqual(snapshot(db, GOOGLE_API_TABLES), api)
            self.assertEqual(snapshot(db, LOCAL), local)
            self.assertEqual(snapshot(db), before)

    def test_v12_mid_migration_failure_and_retry(self):
        db, before, local = self.v12('rollback', False)
        with patch.object(schema, 'GOOGLE_API_SCHEMA', (*GOOGLE_API_SCHEMA, GOOGLE_API_SCHEMA[0])):
            with self.assertRaises(DatabaseError):
                db.initialize()
        with patch.object(schema, 'SCHEMA_VERSION', 12), db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 12)
            self.assertFalse(con.execute("SELECT name FROM sqlite_master WHERE name GLOB 'google_api_*'").fetchall())
        db.lock()
        reopened = self.open('rollback', create=False)
        self.integrity(reopened)
        self.assertEqual(snapshot(reopened), before)
        self.assertEqual(snapshot(reopened, LOCAL), local)

    def test_incomplete_v13_rejected_before_writing(self):
        for legacy in (False, True):
            name = f'incomplete-{legacy}'
            db = self.open(name, legacy=legacy)
            before = local_data(db)
            with db.session(write=True) as con:
                con.execute('ALTER TABLE google_api_calendars DROP COLUMN last_success_at')
            with self.assertRaises(DatabaseError):
                db.initialize()
            self.assertEqual(snapshot(db, LOCAL), before)
            db.lock()
            with self.assertRaises(DatabaseError):
                self.open(name, create=False, legacy=legacy)


class RepositoryTests(DatabaseTest):
    def test_identical_ids_and_scoped_disconnect(self):
        db = self.open()
        local = local_data(db)
        repo, first = connected(db)
        second = repo.save_account('second', '동명', 'scope', SecretBytes(b'second'))
        for account, remote_id in ((second, 'shared'), (first.account, 'other')):
            data = CALENDAR.model_copy(update={'remote_id': remote_id})
            calendar = repo.save_calendar(account, data)
            self.assertEqual(repo.save_calendar(account, data), calendar)
            repo.commit_sync(calendar, [EVENT, EVENT], full=True, next_token='other', query_version=1)
        self.assertEqual(len(snapshot(db, GOOGLE_API_TABLES)['google_api_events']), 3)
        with self.assertRaises(DatabaseError):
            repo.save_account(second.subject, '동명', 'scope', TOKEN, previous=first.account)
        with self.assertRaises(DatabaseError):
            repo.events(first.model_copy(update={'account': second}))
        repo.disconnect_calendar(first)
        self.assertEqual(len(repo.calendars(first.account)), 1)
        repo.disconnect_account(first.account)
        self.assertEqual(repo.accounts(), [second])
        self.assertEqual(repo.refresh_token(second).get_secret_value(), b'second')
        with self.assertRaises(DatabaseError):
            repo.refresh_token(first.account)
        self.assertEqual([len(rows) for rows in snapshot(db, GOOGLE_API_TABLES).values()], [1, 1, 1, 0])
        self.assertEqual(snapshot(db, LOCAL), local)
        self.integrity(db)

    def test_binding_path_client_session_and_lock(self):
        db = self.open()
        repo, item = connected(db)
        other, same = connected(self.open('other'))
        self.assertEqual(item.id, same.id)
        with self.assertRaises(DatabaseError):
            other.events(item)
        wrong = GoogleApiRepository(db, 'another-client')
        self.assertFalse(wrong.accounts())
        with self.assertRaises(DatabaseError):
            wrong.refresh_token(item.account)
        clone = self.root / 'clone' / 'test.db'
        clone.parent.mkdir()
        for old, new in ((db.path, clone), (live.slots_path(db.path), live.slots_path(clone))):
            shutil.copyfile(old, new)
        copied = GoogleApiRepository(self.open('clone', create=False), CLIENT)
        self.assertFalse(copied.accounts())
        with self.assertRaises(DatabaseError):
            copied.events(item)
        relinked = copied.save_account(item.account.subject, 'new', 'scope', SecretBytes(b'new'))
        self.assertFalse(copied.calendars(relinked))
        self.assertEqual(repo.refresh_token(item.account), TOKEN)
        db.change_password(PASSWORD, 'new test password')
        with self.assertRaises(DatabaseError):
            repo.accounts()
        new = GoogleApiRepository(db, CLIENT)
        with self.assertRaises(DatabaseError):
            new.events(item)
        db.lock()
        with self.assertRaises(DatabaseError):
            new.accounts()

    def test_incremental_upsert_exception_and_deletion(self):
        repo, first = connected(self.open())
        event, = repo.events(first)
        self.assertEqual(event.start_value, datetime(2026, 3, 31, 23, tzinfo=timezone.utc))
        self.assertEqual(event.start_zone, 'Asia/Seoul')
        series = GoogleEventInput(remote_event_id='series', start_value='2026-04-01', end_value='2026-04-03',
                                  all_day=True, recurrence=('RRULE:FREQ=WEEKLY',))
        cancelled = GoogleEventInput(remote_event_id='exception', recurring_event_id='series',
                                     original_start='2026-04-08', all_day=True, status='cancelled')
        updated = EVENT.model_copy(update={'etag': '"e2"', 'summary': '수정'})
        second = repo.commit_sync(first, [cancelled, series, updated], full=False, next_token='t2', query_version=1)
        result = {e.remote_event_id: e for e in repo.events(second)}
        self.assertEqual(len(result), 3)
        self.assertEqual(result['series'].recurrence, series.recurrence)
        self.assertEqual(result['series'].end_value, date(2026, 4, 3))
        self.assertEqual(result['exception'].original_start, date(2026, 4, 8))
        self.assertEqual((result['same'].id, result['same'].etag), (event.id, '"e2"'))
        deletion = GoogleEventInput(remote_event_id='series', status='cancelled')
        third = repo.commit_sync(second, [deletion, cancelled], full=False, next_token='t3', query_version=1)
        self.assertEqual(repo.events(third), [result['same']])
        with self.assertRaises(DatabaseError):
            repo.commit_sync(third, [], full=False, next_token='t4', query_version=2)
        empty = repo.commit_sync(third, [], full=True, next_token='t4', query_version=2)
        self.assertFalse(repo.events(empty))
        self.assertEqual(empty.sync_status, 'ready')

    def test_period_detail_and_clear(self):
        db = self.open()
        repo, item = connected(db)
        holiday = GoogleEventInput(remote_event_id='all-day', all_day=True, start_value='2026-03-31',
                                   end_value='2026-04-01')
        current = repo.commit_sync(item, [holiday], full=False, next_token='new', query_version=1)
        days = [date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 2)]
        first, = repo.events(current, start=days[0], end=days[1])
        second, = repo.events(current, start=days[1], end=days[2])
        self.assertTrue(first.all_day)
        self.assertEqual(second.remote_event_id, EVENT.remote_event_id)
        self.assertEqual(repo.event(current, second.id), second)
        other = repo.save_calendar(current.account, CALENDAR.model_copy(update={'remote_id': 'other'}))
        with self.assertRaises(DatabaseError):
            repo.event(other, second.id)
        with self.assertRaises(ValueError):
            repo.commit_sync(other, [second], full=True, next_token='copy', query_version=1)
        cleared = repo.clear_cache(current)
        self.assertEqual((cleared.sync_status, cleared.sync_token, cleared.last_success_at), ('pending', None, None))
        self.assertFalse(repo.events(cleared))
        with self.assertRaises(DatabaseError):
            repo.event(cleared, second.id)

    def test_atomic_failure_after_upsert_or_full_delete(self):
        db = self.open()
        repo, first = connected(db)
        with db.session(write=True) as con:
            con.execute("""CREATE TRIGGER simulate_failure BEFORE UPDATE OF sync_token ON google_api_calendars
                           BEGIN SELECT RAISE(ABORT, 'private-error-marker'); END""")
        before = snapshot(db, GOOGLE_API_TABLES)
        revision = db.topic_versions(['calendar'])
        for full in (False, True):
            with self.assertRaises(DatabaseError) as caught:
                repo.commit_sync(first, [EVENT.model_copy(update={'summary': '변경'})],
                                 full=full, next_token='new', query_version=1)
            self.assertNotIn('private-', str(caught.exception))
            self.assertEqual(snapshot(db, GOOGLE_API_TABLES), before)
            self.assertEqual(db.topic_versions(['calendar']), revision)

    def test_stale_visibility_authorization_and_error(self):
        db = self.open()
        repo, first = connected(db)
        failed = repo.record_error(first, 'network')
        self.assertEqual(failed.sync_status, 'error')
        self.assertEqual((failed.sync_token, failed.last_success_at), (first.sync_token, first.last_success_at))
        hidden = repo.set_preferences(failed, visible=False, sync_enabled=True)
        self.assertFalse(repo.events(hidden))
        paused = repo.set_preferences(hidden, visible=True, sync_enabled=False)
        self.assertEqual(len(repo.events(paused)), 1)
        current = repo.set_preferences(paused, visible=True, sync_enabled=True)
        for stale in (first, hidden, paused, failed, current.model_copy(update={'sync_token': 'wrong'})):
            with self.assertRaises(DatabaseError):
                repo.commit_sync(stale, [], full=False, next_token='late', query_version=1)
        reader = repo.save_calendar(first.account, CALENDAR.model_copy(update={'access_role': 'reader'}))
        self.assertFalse(repo.events(reader))
        self.assertIsNone(reader.sync_token)
        with self.assertRaises(DatabaseError):
            repo.commit_sync(reader, [], full=False, next_token='late', query_version=1)
        renewed = repo.save_account(first.account.subject, '별칭', 'scope', TOKEN, previous=first.account)
        with self.assertRaises(DatabaseError):
            repo.events(reader)
        expired = repo.require_reconnect(renewed)
        with self.assertRaises(DatabaseError):
            repo.refresh_token(expired)
        with db.session() as con:
            self.assertIsNone(con.execute('SELECT refresh_token FROM google_api_accounts').fetchone()[0])
        repo.disconnect_account(expired)

    def test_minimum_fields_and_private_errors(self):
        db = self.open()
        repo, item = connected(db)
        event, = repo.events(item)
        for obj in (item, item.account, event, repo.refresh_token(item.account)):
            self.assertNotIn('private-', repr(obj))
        with self.assertRaises(ValidationError) as caught:
            GoogleEventInput.model_validate(dict(EVENT.model_dump(), attendees=['private-input']))
        self.assertNotIn('private-', str(caught.exception))
        for bad_time in ('2026-04-01T08:00:00', 'private-input'):
            with self.assertRaises(ValidationError) as caught:
                GoogleEventInput.model_validate(dict(EVENT.model_dump(), start_value=bad_time))
            self.assertNotIn('private-', str(caught.exception))
        with self.assertRaises(ValueError):
            repo.record_error(item, 'private-untrusted-error')
        with self.assertRaises(ValueError):
            repo.commit_sync(item, [], full=False, next_token='', query_version=1)
        self.assertNotIn(b'private-', db.path.read_bytes())


class BackupTests(DatabaseTest):
    def target(self, name):
        db = live.open_live_database(PASSWORD, self.root / name / 'test.db', create=True,
                                     recovery_material=live.issue_recovery_material(PASSWORD))
        self.addCleanup(db.lock)
        return db

    def check_clean(self, path, credential, kind='full', version=schema.SCHEMA_VERSION):
        with restore_source.open_source(path, credential, BackupOperation()) as (source, info, metadata):
            self.assertEqual((info['kind'], info['schema_version']), (kind, version))
            with source.session() as con:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertFalse(set(GOOGLE_API_TABLES) & tables)
                self.assertNotIn('private-', str(metadata))
                for table in tables:
                    for row in con.execute(f'SELECT * FROM "{table}"'):
                        self.assertNotIn('private-', repr(tuple(row)))
                        self.assertNotIn('google_api_', repr(tuple(row)))
                if kind == 'full':
                    self.assertEqual(con.execute('SELECT title FROM calendar_events').fetchone()[0], 'local-marker')
                    self.assertEqual(con.execute('SELECT ics FROM google_calendar_subscriptions').fetchone()[0],
                                     b'ics-marker')
                else:
                    manifest = con.execute('SELECT payload FROM partial_backup').fetchone()[0]
                    self.assertEqual('google_calendar_subscriptions' in manifest, kind == 'personal')

    def test_full_and_partial_roundtrip_and_safety(self):
        source = self.open()
        with source.session(write=True) as con:
            con.execute("UPDATE school_settings SET counselor_role='전문상담사' WHERE id=1")
        local_data(source)
        repo, item = connected(source)
        repo.save_split(item, GoogleSplit(api_calendar_id=item.id, parent_id='private-parent',
                                         parent_etag='"private-tag"', head_rule='RRULE:FREQ=DAILY;COUNT=2',
                                         tail_id='private-tail', tail_digest='private-digest'))
        for kind in ('full', 'personal', 'counseling_school'):
            with self.subTest(kind=kind):
                path = independent_backup.create(source, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
                self.check_clean(path, PASSWORD, kind)
                target = self.target(kind)
                local_data(target)
                connected(target)
                plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                self.assertFalse(any(snapshot(plan.candidate, GOOGLE_API_TABLES).values()))
                safety = backup_files.apply_restore(target, plan, current_password=PASSWORD)
                self.assertTrue(target.is_locked)
                db = self.open(kind, create=False)
                self.integrity(db)
                self.assertFalse(any(snapshot(db, GOOGLE_API_TABLES).values()))
                with db.session() as con:
                    role = con.execute('SELECT counselor_role FROM school_settings WHERE id=1').fetchone()[0]
                    self.assertEqual(role, '전문상담교사' if kind == 'counseling_school' else '전문상담사')
                    self.assertFalse({r[0] for r in con.execute('SELECT name FROM sqlite_sequence')}
                                     & GOOGLE_API_TABLES.keys())
                    self.assertEqual(con.execute('SELECT ics FROM google_calendar_subscriptions').fetchone()[0],
                                     b'ics-marker')
                    self.assertEqual(con.execute('SELECT title FROM calendar_events').fetchone()[0], 'local-marker')
                self.check_clean(safety, independent_backup.managed_credential(db))

    def test_automatic_external_and_reset_backups(self):
        db = self.target('auto')
        local_data(db)
        connected(db)
        credential = independent_backup.managed_credential(db)
        external_backup.save_external_backup_settings(db, enabled=True, root=self.root, retain=2)
        result = automatic_backup.run_automatic_backup(db)
        self.assertEqual(result['status'], 'created')
        self.assertEqual(result['external']['status'], 'copied')
        for path in (result['path'], result['external']['path']):
            self.check_clean(Path(path), credential)
        self.assertEqual(external_backup.copy_external_backup(db, db.path)['status'], 'failed')
        self.check_clean(maintenance.reset_database(db), credential)
        self.assertTrue(db.is_locked)

    def test_legacy_manual_exports_and_reject_unknown_tables(self):
        db = self.open(legacy=True)
        local_data(db)
        # 비밀번호 형식에는 실제 연결을 허용하지 않는다. 잔존 행을 직접 심어 내보내기를 검사한다.
        with db.session(write=True) as con:
            con.execute("""INSERT INTO google_api_accounts
                (subject,label,db_scope,client_id,granted_scopes,refresh_token,state)
                VALUES('private-sub','name','scope','client','scope',?,'connected')""", (TOKEN.get_secret_value(),))
        for kind in ('full', 'personal', 'counseling_school'):
            self.check_clean(backup_files.create_local_backup(db, kind=kind), PASSWORD, kind)
        with db.session(write=True) as con:
            con.execute('CREATE TABLE unknown_private_table(id INTEGER PRIMARY KEY)')
        for kind in ('full', 'personal', 'counseling_school'):
            with self.assertRaises(DatabaseError):
                backup_files.create_local_backup(db, kind=kind)

    def test_authenticated_v12_backup_compatibility(self):
        ddl = tuple(sql.replace(schema.REVIEW_COLUMN + ', ', '').replace(
                        'template_id TEXT, template_version', 'status TEXT, template_id TEXT, template_version')
                    if sql.startswith(tuple(f'CREATE TABLE {t} ' for t in schema.REPORT_CONTENT_TABLES)) else sql
                    for sql in schema.SCHEMA if sql != schema.GENOGRAM_SCHEMA and sql not in schema.GOAL_CHANGE_SCHEMA)
        columns = restore_source.full_columns(12)
        with patch.multiple(schema, SCHEMA_VERSION=12, SCHEMA=ddl, GOOGLE_API_SCHEMA=()), \
                patch.object(live, 'SCHEMA_VERSION', 12), patch.object(backup_keys, 'SCHEMA_VERSION', 12), \
                patch.object(partial_backup, 'SCHEMA_VERSION', 12), patch.object(independent_backup, 'SCHEMA_VERSION', 12), \
                patch.object(partial_backup_files, 'SCHEMA_VERSION', 12), \
                patch.object(partial_backup, 'COLUMNS', columns):
            source = self.open()
            local_data(source)
            seed(source)
            with source.session(write=True) as con:
                con.execute('ALTER TABLE school_settings DROP COLUMN counselor_role')
                old_school = con.execute("SELECT sql FROM sqlite_master WHERE name='school_settings'").fetchone()[0]
                for table, extra, values in (
                        ('case_reports', '', ''),
                        ('case_report_versions', ',html', ",'이전 본문'"),
                        ('case_report_drafts', ',html,session_id,base_revision', ",'임시 본문','session',1")):
                    con.execute(f"""INSERT INTO {table}
                        (case_id,kind,format,status,revision,created_at,updated_at,author{extra})
                        SELECT id,'intake','legacy_html','completed',1,created_at,updated_at,author{values}
                        FROM counseling_cases WHERE id=1""")
            backup_ddl = tuple(old_school if sql.startswith('CREATE TABLE school_settings (') else sql for sql in ddl)
            with patch.object(independent_backup, 'SCHEMA', backup_ddl):
                paths = {kind: independent_backup.create(source, self.root / f'old-{kind}.mnbak', PASSWORD, kind=kind)
                         for kind in ('full', 'personal', 'counseling_school')}
        for kind, path in paths.items():
            self.check_clean(path, PASSWORD, kind, version=12)
            target = self.target(kind)
            connected(target)
            plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
            backup_files.apply_restore(target, plan, current_password=PASSWORD)
            restored = self.open(kind, create=False)
            self.integrity(restored)
            if kind != 'personal':
                with restored.session() as con:
                    self.assertEqual(con.execute('SELECT revision FROM case_reports').fetchone()[0], 1)
                    self.assertEqual(con.execute('SELECT html FROM case_report_versions').fetchone()[0], '이전 본문')
                    self.assertEqual(con.execute('SELECT html FROM case_report_drafts').fetchone()[0], '임시 본문')
                    for table in schema.REPORT_CONTENT_TABLES:
                        self.assertIsNone(con.execute(f'SELECT review_json FROM {table}').fetchone()[0])
            self.assertFalse(any(snapshot(restored, GOOGLE_API_TABLES).values()))

    def test_injected_table_sequence_and_failed_replacement(self):
        db = self.target('target')
        connected(db)
        original = snapshot(db, GOOGLE_API_TABLES)
        old = self.open('old', legacy=True)
        for sql in (GOOGLE_API_SCHEMA[0], "INSERT INTO sqlite_sequence VALUES('google_api_events',7)"):
            path = backup_files.create_local_backup(old)
            with Database(PASSWORD, path).session(write=True) as con:
                con.execute(sql)
            with self.assertRaises(DatabaseError):
                backup_files.prepare_restore(db, path, PASSWORD)
        path = backup_files.create_local_backup(old, kind='personal')
        plan = backup_files.prepare_restore(db, path, PASSWORD, expected_kind='personal')
        move = live._move

        def fail_publish(source, destination, **kwargs):
            if destination == db.path:
                raise OSError()
            return move(source, destination, **kwargs)

        with patch.object(live, '_move', fail_publish), self.assertRaises(DatabaseError):
            backup_files.apply_restore(db, plan, current_password=PASSWORD)
        self.assertFalse(db.is_locked)
        self.assertEqual(snapshot(db, GOOGLE_API_TABLES), original)

    def test_reset_and_handover(self):
        for name, reset in (('reset', maintenance.reset_counseling_data),
                            ('handover', lambda db: maintenance.soft_reset_database(db, '가상교사'))):
            db = self.open(name)
            connected(db)
            reset(db)
            self.assertTrue(db.is_locked)
            self.assertFalse(any(snapshot(self.open(name, create=False), GOOGLE_API_TABLES).values()))

    def test_rotation_preserves_live_data_and_excludes_archive(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                self.check_rotation(interrupted)

    def check_rotation(self, interrupted):
        db = self.open(f'rotation-{interrupted}')
        local = local_data(db)
        repo, item = connected(db)
        new = 'synthetic new password'
        plan, code = key_rotation.prepare_rotation(db, PASSWORD, new)
        self.addCleanup(plan.close)
        if interrupted:
            move = live._move

            def interrupt_publish(source, destination, **kwargs):
                if destination == db.path:
                    raise OSError()
                return move(source, destination, **kwargs)

            with patch.object(live, '_move', interrupt_publish), self.assertRaises(DatabaseError):
                key_rotation.confirm_rotation(db, PASSWORD, new, plan, code)
            self.assertTrue(live.rotation_pending(db.path))
            previous = live._pending(db.path) / 'previous.db'
            original = previous.read_bytes()
            previous.write_bytes(original + b'changed')
            with self.assertRaises(DatabaseError):
                live.open_live_database(new, db.path)
            previous.write_bytes(original)
        else:
            key_rotation.confirm_rotation(db, PASSWORD, new, plan, code)
        with self.assertRaises(DatabaseError):
            repo.events(item)
        reopened = live.open_live_database(new, db.path)
        self.addCleanup(reopened.lock)
        self.assertEqual(snapshot(reopened, LOCAL), local)
        current = GoogleApiRepository(reopened, CLIENT)
        self.assertEqual(current.refresh_token(current.accounts()[0]), TOKEN)
        previous, = db.path.parent.glob('test.db.before-rotation-*/previous.db')
        archive = live.open_live_database(PASSWORD, previous)
        self.addCleanup(archive.lock)
        self.assertEqual(snapshot(archive, LOCAL), local)
        self.assertFalse(any(snapshot(archive, GOOGLE_API_TABLES).values()))
