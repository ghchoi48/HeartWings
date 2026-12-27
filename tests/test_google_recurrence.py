"""합성 Google 반복 일정, 모의 전송기와 임시 SQLCipher DB만 사용한다."""

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
from pydantic import SecretBytes

from maeumnarae.core.google_api_models import GoogleApiEvent, GoogleEventWrite
from maeumnarae.services.calendar import google_recurrence as recurrence
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import calendar_input, event_body, event_input
from maeumnarae.services.calendar.google_sync import GoogleSyncService
from tests.test_case_management import DatabaseTest, snapshot
from tests.test_google_api import CALENDAR, EVENT, error, ok, page
from tests.test_google_api_storage import LOCAL, local_data
from tests.test_google_auth import CLIENT, SCOPES, response

MARCH = date(2026, 3, 1)
APRIL = date(2026, 4, 1)
DAY = timedelta(days=1)
RULE = 'RRULE:FREQ=DAILY;COUNT=5'
MASTER = dict(EVENT, id='parent', end={'date': '2026-03-02'}, recurrence=[RULE])
INSTANCE = dict(EVENT, id='remote-instance', recurringEventId='parent', originalStartTime={'date': '2026-03-03'},
                start={'date': '2026-03-03'}, end={'date': '2026-03-04'}, etag='"instance"')
CANCEL = dict(id=INSTANCE['id'], status='cancelled', recurringEventId='parent',
              originalStartTime=INSTANCE['originalStartTime'])
MOVED = dict(INSTANCE, start={'date': '2026-04-05'}, end={'date': '2026-04-06'}, etag='"moved"')
DRAFT = GoogleEventWrite(summary='private-changed')


def daily(day, *rules, length=1):
    return dict(MASTER, start={'date': day.isoformat()}, end={'date': (day + DAY * length).isoformat()},
                recurrence=list(rules))


def timed(first, zone, *rules):
    return dict(MASTER, start=dict(dateTime=first.isoformat(), timeZone=zone),
                end=dict(dateTime=(first + timedelta(minutes=30)).isoformat(), timeZone=zone),
                recurrence=list(rules))


def period(*rows, start=MARCH, end=APRIL):
    items = [GoogleApiEvent(id=i, api_calendar_id=1, **event_input(row, 'owner').model_dump())
             for i, row in enumerate(rows, 1)]
    return recurrence.occurrences(SimpleNamespace(id=1), items, start=start, end=end)


def starts(*rows, **kwargs):
    result = period(*rows, **kwargs)
    if result.warning:
        raise AssertionError(result.warning)
    return [item.start for item in result.items]


class RecurrenceTests(TestCase):
    def test_month_end_and_last_day(self):
        day = date(2026, 1, 31)
        limit = date(2026, 6, 1)
        self.assertEqual(starts(daily(day, 'RRULE:FREQ=MONTHLY;COUNT=3'), start=day, end=limit),
                         [day, date(2026, 3, 31), date(2026, 5, 31)])
        self.assertEqual(starts(daily(day, 'RRULE:FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=3'), start=day, end=limit),
                         [day, date(2026, 2, 28), date(2026, 3, 31)])

    def test_leap_year_skips_invalid_dates(self):
        row = daily(date(2024, 2, 29), 'RRULE:FREQ=YEARLY;COUNT=2')
        for year, expected in ((2025, []), (2028, [date(2028, 2, 29)]), (2032, [])):
            self.assertEqual(starts(row, start=date(year, 1, 1), end=date(year, 5, 1)), expected)

    def test_multi_weekday_interval_until_inclusive(self):
        row = daily(MARCH + DAY, 'RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE,FR;UNTIL=20260318')
        self.assertEqual([d.day for d in starts(row)], [2, 4, 6, 16, 18])

    def test_all_day_overlap_rdate_exdate_and_duplicate(self):
        row = daily(MARCH - DAY, 'RRULE:FREQ=DAILY;COUNT=4', 'RDATE;VALUE=DATE:20260301,20260305',
                    'EXDATE;VALUE=DATE:20260301,20260303', length=2)
        result = period(row)
        self.assertEqual([i.start for i in result.items], [MARCH - DAY, MARCH + DAY, MARCH + 4 * DAY])
        self.assertTrue(all(type(i.start) is date and i.end - i.start == 2 * DAY for i in result.items))
        self.assertEqual(starts(row, start=MARCH + DAY, end=MARCH + 2 * DAY), [MARCH + DAY])

    def test_dst_spring_gap_does_not_consume_count(self):
        zone = 'America/New_York'
        row = timed(datetime(2026, 3, 7, 2, 30, tzinfo=ZoneInfo(zone)), zone, 'RRULE:FREQ=DAILY;COUNT=3')
        self.assertEqual([(i.day, i.hour) for i in starts(row)], [(7, 7), (9, 6), (10, 6)])

    def test_dst_fall_fold_once_and_timed_until(self):
        zone = 'America/New_York'
        row = timed(datetime(2026, 10, 31, 1, 30, tzinfo=ZoneInfo(zone)), zone,
                    'RRULE:FREQ=DAILY;UNTIL=20261102T063000Z')
        moments = starts(row, start=date(2026, 10, 31), end=date(2026, 11, 5))
        self.assertEqual([(i.day, i.hour) for i in moments], [(31, 5), (1, 5), (2, 6)])

    def test_dst_explicit_second_fold_start_does_not_duplicate(self):
        row = timed(datetime.fromisoformat('2026-11-01T01:30:00-05:00'), 'America/New_York',
                    'RRULE:FREQ=DAILY;COUNT=2')
        moments = starts(row, start=date(2026, 11, 1), end=date(2026, 11, 4))
        self.assertEqual([(i.day, i.hour) for i in moments], [(1, 6), (2, 6)])

    def test_iana_dates_and_kst_boundary(self):
        zone = 'America/Los_Angeles'
        row = timed(datetime(2026, 3, 1, 10, tzinfo=ZoneInfo(zone)), zone,
                    'RRULE:FREQ=WEEKLY;COUNT=2', 'EXDATE;TZID=America/Los_Angeles:20260308T100000',
                    'RDATE:20260309T170000Z')
        self.assertEqual(starts(row, end=MARCH + DAY), [])
        self.assertEqual([(i.day, i.hour) for i in starts(row)], [(1, 18), (9, 17)])

    def test_move_in_out_and_cancelled_no_duplicate(self):
        self.assertEqual([d.day for d in starts(MOVED, MASTER)], [1, 2, 4, 5])
        april = period(MASTER, MOVED, start=APRIL, end=APRIL + 10 * DAY)
        self.assertEqual(len(april.items), 1)
        item = april.items[0]
        self.assertTrue(item.is_exception)
        self.assertEqual((item.master.remote_event_id, item.original_start), ('parent', MARCH + 2 * DAY))
        self.assertEqual([d.day for d in starts(CANCEL, MASTER)], [1, 2, 4, 5])
        self.assertFalse(starts(MOVED, start=APRIL, end=APRIL + 10 * DAY))

    def test_infinite_daily_jumps_to_window_and_rejects_unbounded_frequency(self):
        row = daily(date(1600, 1, 1), 'RRULE:FREQ=DAILY')
        with patch.object(recurrence, 'rrulestr', wraps=recurrence.rrulestr) as expand:
            self.assertEqual(len(starts(row)), 31)
            self.assertGreaterEqual(expand.call_args.kwargs['dtstart'].date(), MARCH - DAY * 4)
        invalid = period(daily(MARCH, 'RRULE:FREQ=SECONDLY'), EVENT)
        self.assertTrue(invalid.warning)
        self.assertEqual(len(invalid.items), 1)
        with self.assertRaises(ValueError):
            period(row, end=MARCH + 367 * DAY)

    def test_input_rejects_invalid_rules_and_unsafe_properties(self):
        for rule in ('RRULE:FREQ=DAILY;COUNT=2;UNTIL=20260303', 'RRULE:FREQ=DAILY;INTERVAL=0',
                     'RRULE:FREQ=WEEKLY;BYDAY=TU', 'DTSTART:20260301', 'RDATE:20260301T010000Z',
                     'RRULE:FREQ=DAILY\r\nATTENDEE:private', 'RRULE:FREQ=MONTHLY;BYDAY=-1FR'):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                event_body(GoogleEventWrite(start=MARCH, end=MARCH + DAY, recurrence=(rule,)), create=True)
        start = datetime(2026, 3, 1, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            event_body(GoogleEventWrite(start=start, end=start + DAY, recurrence=(RULE,)), create=True)

    def test_timed_split_uses_utc_cutoff_and_retains_week_interval(self):
        zone = 'America/New_York'
        rule = 'RRULE:FREQ=WEEKLY;BYDAY=SU,MO;INTERVAL=2'
        row = timed(datetime(2026, 3, 1, 9, tzinfo=ZoneInfo(zone)), zone, rule)
        item = period(row).items[2]
        head, tail = recurrence.split_rules(item.master, item.original_start)
        self.assertEqual(head, (rule + ';UNTIL=20260315T125959Z',))
        self.assertEqual(tail, (rule,))


class SeriesTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.requests = []
        self.remote = {'parent': MASTER, INSTANCE['id']: INSTANCE}
        self.instances = [INSTANCE]
        self.changes = []
        self.metadata = CALENDAR
        self.fail = {}

    async def asyncSetUp(self):
        self.service = self.connect()
        self.repo = self.service.repo
        self.account = self.repo.save_account('sub', '별칭', SCOPES, SecretBytes(b'refresh'))
        self.calendar = self.repo.save_calendar(self.account, calendar_input(CALENDAR))
        self.seed(MASTER)

    def connect(self):
        service = GoogleSyncService(self.db, CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(service.close)
        return service

    def seed(self, *rows):
        events = [event_input(row, 'owner') for row in rows]
        self.calendar = self.repo.commit_sync(self.calendar, events, full=True, next_token='old', query_version=1)

    async def send(self, request):
        if request.url.host == 'oauth2.googleapis.com':
            return response()
        self.requests.append(request)
        method = request.method
        path = request.url.path
        key = path.split('/')[-1]
        if '/calendarList/' in path:
            return ok(**self.metadata)
        if key == 'instances':
            return page(self.instances)
        if key == 'events' and method == 'GET':
            return page(self.changes, nextSyncToken='next')
        if method == 'GET':
            return ok(**self.remote[key]) if key in self.remote else error(404)
        mode = self.fail.pop(method, None)
        if isinstance(mode, int):
            return error(mode)
        if mode == 'before':
            raise httpx.ReadTimeout('private')
        if method == 'DELETE':
            self.remote.pop(key)
            return httpx.Response(204)
        body = json.loads(request.content)
        if method == 'POST':
            key = body['id']
            self.remote[key] = dict(body, status='confirmed', etag='"created"')
        else:
            self.remote[key] = dict(self.remote[key], **body, etag='"patched"')
        if mode == 'after':
            raise httpx.ReadTimeout('private')
        return ok(**self.remote[key])

    def writes(self):
        return [r for r in self.requests if r.method != 'GET']

    async def items(self, calendar=None, start=MARCH, end=APRIL):
        return (await self.service.occurrences(calendar or self.calendar, start=start, end=end)).items

    async def editor(self, scope='following', index=2):
        return await self.service.edit_occurrence(self.calendar, (await self.items())[index], scope=scope)

    async def test_create_allowed_fields_and_no_local_changes(self):
        before = local_data(self.db)
        editor = await self.service.edit(self.calendar)
        rules = (RULE, 'RDATE;VALUE=DATE:20260307', 'EXDATE;VALUE=DATE:20260304')
        result = await editor.save(GoogleEventWrite(start=MARCH, end=MARCH + DAY, summary='새 일정', recurrence=rules))
        body = json.loads(self.writes()[0].content)
        self.assertEqual(set(body), {'summary', 'start', 'end', 'recurrence', 'id'})
        self.assertEqual(result.event.recurrence, rules)
        self.assertEqual(snapshot(self.db, LOCAL), before)
        self.assertNotIn('private', repr(await self.items(result.calendar)))

    async def test_change_zone_for_series_uses_event_zone_not_calendar_zone(self):
        row = timed(datetime(2026, 3, 1, 9, tzinfo=ZoneInfo('Asia/Seoul')), 'Asia/Seoul',
                    'RRULE:FREQ=WEEKLY;COUNT=2')
        self.seed(row)
        self.remote['parent'] = row
        zone = 'America/New_York'
        first = datetime(2026, 3, 1, 9, tzinfo=ZoneInfo(zone))
        draft = GoogleEventWrite(start=first, end=first + timedelta(minutes=30), start_zone=zone, end_zone=zone)
        result = await (await self.editor('all', index=1)).save(draft)
        body = json.loads(self.writes()[0].content)
        self.assertEqual(set(body), {'start', 'end'})
        self.assertEqual((body['start']['timeZone'], body['end']['timeZone']), (zone, zone))
        self.assertEqual([i.display_start.hour for i in await self.items(result.calendar)], [23, 22])

    async def test_opening_one_does_not_reschedule_list(self):
        self.service._schedule.completed(self.calendar, 0)
        before = self.service._schedule.due.copy()
        await self.editor('one')
        self.assertEqual(self.service._schedule.due, before)
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.requests[0].url.path.endswith('/instances'))

    async def test_one_no_change_does_not_create_cached_exception(self):
        result = await (await self.editor('one')).save(GoogleEventWrite(summary=MASTER['summary']))
        self.assertEqual(result.status, 'saved')
        self.assertFalse(self.writes())
        self.assertFalse(self.repo.has_exceptions(result.calendar, MASTER['id']))

    async def test_wrong_account_or_forged_date_cannot_open(self):
        from dataclasses import replace

        item = (await self.items())[2]
        other = self.repo.save_account('elsewhere', '다른 계정', SCOPES, SecretBytes(b'other'))
        sibling = self.repo.save_calendar(other, calendar_input(CALENDAR))
        for calendar, changed in ((sibling, item), (self.calendar, replace(item, original_start=MARCH))):
            with self.assertRaises(GoogleApiError):
                await self.service.edit_occurrence(calendar, changed, scope='one')
        self.assertFalse(self.requests)

    async def test_move_one_and_edit_moved(self):
        editor = await self.editor('one')
        self.assertIn('timeMax', self.requests[0].url.params)
        result = await editor.save(GoogleEventWrite(start=APRIL + 4 * DAY, end=APRIL + 5 * DAY))
        write, = self.writes()
        self.assertTrue(write.url.path.endswith('/' + INSTANCE['id']))
        self.assertEqual(write.headers['If-Match'], '"instance"')
        self.assertEqual(set(json.loads(write.content)), {'start', 'end'})
        self.assertEqual([i.start.day for i in await self.items(result.calendar)], [1, 2, 4, 5])
        item, = await self.items(result.calendar, APRIL, APRIL + 10 * DAY)
        self.instances = [self.remote[INSTANCE['id']]]
        again = await self.service.edit_occurrence(result.calendar, item, scope='one')
        result = await again.save(DRAFT)
        self.assertEqual(result.event.original_start, MARCH + 2 * DAY)
        self.assertEqual(result.event.summary, DRAFT.summary)

    async def test_cancel_one_requires_confirmation_and_keeps_tombstone(self):
        editor = await self.editor('one')
        self.assertEqual((await editor.delete()).status, 'cancelled')
        self.assertFalse(self.writes())
        result = await editor.delete(confirmed=True)
        self.assertEqual(self.writes()[0].method, 'DELETE')
        self.assertEqual((result.event.recurring_event_id, result.event.original_start), ('parent', MARCH + 2 * DAY))
        self.assertEqual([i.start.day for i in await self.items(result.calendar)], [1, 2, 4, 5])

    async def test_ambiguous_instance_and_concurrent_changes_are_rejected(self):
        for instances in ([], [INSTANCE, INSTANCE], [CANCEL]):
            self.instances = instances
            with self.assertRaises(GoogleApiError):
                await self.editor('one')
        self.instances = [INSTANCE]
        editor = await self.editor('one')
        self.remote[INSTANCE['id']] = dict(INSTANCE, etag='"updated"')
        with self.assertRaisesRegex(GoogleApiError, '바뀌'):
            await editor.save(DRAFT)
        self.assertFalse(self.writes())

    async def test_edit_all_without_rewriting_rule_and_update_rule(self):
        result = await (await self.editor('all')).save(DRAFT)
        write, = self.writes()
        self.assertEqual(json.loads(write.content), {'summary': DRAFT.summary})
        self.assertEqual(write.headers['If-Match'], MASTER['etag'])
        self.assertEqual({i.event.summary for i in await self.items(result.calendar)}, {DRAFT.summary})
        self.calendar = result.calendar
        result = await (await self.editor('all')).save(GoogleEventWrite(recurrence=('RRULE:FREQ=WEEKLY',)))
        self.assertEqual([i.start.day for i in await self.items(result.calendar)], [1, 8, 15, 22, 29])

    async def test_delete_all_from_first(self):
        result = await (await self.editor(index=0)).delete(confirmed=True)
        self.assertEqual(result.status, 'deleted')
        self.assertEqual([r.method for r in self.writes()], ['DELETE'])
        self.assertFalse(await self.items(result.calendar))

    async def test_following_splits_count_and_preserves_token(self):
        editor = await self.editor()
        result = await editor.save(DRAFT)
        self.assertEqual((result.status, result.calendar.sync_token), ('saved', 'old'))
        create, trim = self.writes()
        self.assertEqual((create.method, trim.method), ('POST', 'PATCH'))
        self.assertEqual(json.loads(create.content)['recurrence'], ['RRULE:FREQ=DAILY;COUNT=3'])
        self.assertEqual(json.loads(trim.content), {'recurrence': ['RRULE:FREQ=DAILY;COUNT=2']})
        self.assertEqual(trim.headers['If-Match'], MASTER['etag'])
        self.assertIsNone(self.repo.pending_split(result.calendar))
        self.assertEqual([i.event.summary for i in await self.items(result.calendar)],
                         [MASTER['summary']] * 2 + [DRAFT.summary] * 3)
        with self.assertRaises(GoogleApiError):
            await editor.save(DRAFT)

    async def test_delete_following_only_trims_unbounded(self):
        row = dict(MASTER, recurrence=['RRULE:FREQ=DAILY'])
        self.remote['parent'] = row
        self.seed(row)
        result = await (await self.editor()).delete(confirmed=True)
        write, = self.writes()
        self.assertEqual(json.loads(write.content), {'recurrence': ['RRULE:FREQ=DAILY;UNTIL=20260302']})
        self.assertEqual(len(await self.items(result.calendar)), 2)

    async def test_split_rejected_trim_compensates_only_new_event(self):
        self.fail['PATCH'] = 400
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'rolled_back')
        create, trim, remove = self.writes()
        self.assertEqual(remove.method, 'DELETE')
        self.assertTrue(remove.url.path.endswith('/' + json.loads(create.content)['id']))
        self.assertEqual(remove.headers['If-Match'], '"created"')
        self.assertEqual(self.remote['parent'], MASTER)
        self.assertIsNone(self.repo.pending_split(result.calendar))
        self.assertEqual(len(await self.items(result.calendar)), 5)

    async def test_split_lost_trim_response_reads_both_without_reposting(self):
        self.fail['PATCH'] = 'after'
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'saved')
        self.assertEqual([r.method for r in self.writes()], ['POST', 'PATCH'])
        self.assertEqual(len(await self.items(result.calendar)), 5)

    async def test_split_lost_cache_commit_keeps_journal_and_recovers(self):
        editor = await self.editor()
        with patch.object(self.repo, 'commit_changes', side_effect=RuntimeError('private')):
            result = await editor.save(DRAFT)
        self.assertEqual(result.status, 'unknown')
        self.assertTrue(self.repo.pending_split(self.calendar))
        final = await editor.check_result()
        self.assertEqual(final.status, 'saved')
        self.assertEqual(len(await self.items(final.calendar)), 5)
        self.assertEqual([r.method for r in self.writes()], ['POST', 'PATCH'])

    async def test_new_tail_deleted_elsewhere_never_trims_original(self):
        async def disappear(request):
            result = await self.send(request)
            if request.method == 'POST':
                self.remote.pop(json.loads(request.content)['id'])
            return result

        self.service._transport = httpx.MockTransport(disappear)
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'unknown')
        self.assertEqual([r.method for r in self.writes()], ['POST'])
        self.assertEqual(self.remote['parent'], MASTER)
        self.assertTrue(self.repo.pending_split(self.calendar))

    async def test_split_create_rejected_leaves_original_and_no_journal(self):
        self.fail['POST'] = 400
        with self.assertRaises(GoogleApiError):
            await (await self.editor()).save(DRAFT)
        self.assertEqual(self.remote['parent'], MASTER)
        self.assertEqual([r.method for r in self.writes()], ['POST'])
        current = self.repo.current_calendar(self.calendar)
        self.assertIsNone(self.repo.pending_split(current))

    async def test_post_rejection_during_compensation_has_guarded_resume(self):
        self.fail.update(PATCH=400, DELETE=412)
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'unknown')
        self.assertEqual(self.repo.pending_split(self.calendar).phase, 'reverting')
        checked = await self.service.check_split(self.calendar)
        self.assertEqual(checked.status, 'unknown')
        self.assertEqual(len(self.writes()), 3)
        resolved = await self.service.check_split(self.calendar, finish=True)
        self.assertEqual(resolved.status, 'rolled_back')
        self.assertIsNone(self.repo.pending_split(resolved.calendar))

    async def test_unconfirmed_tail_after_restart_and_explicit_finish(self):
        self.fail['POST'] = 'after'
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'unknown')
        pending = self.repo.pending_split(self.calendar)
        self.assertNotIn('private', repr(pending))
        await self.service.close()
        self.db.lock()
        self.db = self.open(create=False)
        self.service = self.connect()
        self.repo = self.service.repo
        self.calendar, = self.repo.sync_targets()
        self.changes = [self.remote[pending.tail_id]]
        self.calendar = await self.service.sync(self.calendar)
        listing = await self.service.occurrences(self.calendar, start=MARCH, end=APRIL)
        self.assertTrue(listing.warning)
        self.assertEqual(len(listing.items), 5)
        with self.assertRaisesRegex(GoogleApiError, '저장 결과'):
            await self.editor()
        self.assertEqual((await self.service.check_split(self.calendar)).status, 'unknown')
        self.assertEqual(len(self.writes()), 1)
        final = await self.service.check_split(self.calendar, finish=True)
        self.assertEqual(final.status, 'saved')
        self.assertEqual([r.method for r in self.writes()], ['POST', 'PATCH'])
        self.assertEqual(len(await self.items(final.calendar)), 5)

    async def test_uncertain_trim_does_not_delete_and_refuses_changed_tail(self):
        self.fail['PATCH'] = 'before'
        result = await (await self.editor()).save(DRAFT)
        self.assertEqual(result.status, 'unknown')
        pending = self.repo.pending_split(self.calendar)
        self.remote[pending.tail_id]['etag'] = '"elsewhere"'
        self.assertEqual((await self.service.check_split(self.calendar, finish=True)).status, 'unknown')
        self.assertEqual([r.method for r in self.writes()], ['POST', 'PATCH'])
        self.changes = [MASTER]
        current = await self.service.accept_web_changes(self.calendar, confirmed=True)
        self.assertIsNone(self.repo.pending_split(current))

    async def test_incremental_move_cancel_reinstate_and_parent_delete(self):
        for changes, march, april in (([MOVED], 4, 1), ([CANCEL], 4, 0), ([INSTANCE], 5, 0),
                                      ([dict(id='parent', status='cancelled'), MOVED], 0, 0)):
            self.changes = changes
            self.calendar = await self.service.sync(self.calendar)
            self.assertIn('syncToken', self.requests[-1].url.params)
            self.assertEqual(len(await self.items()), march)
            self.assertEqual(len(await self.items(start=APRIL, end=APRIL + 6 * DAY)), april)
        self.assertFalse(self.repo.events(self.calendar))

    async def test_exceptions_and_complex_rules_protected(self):
        for row in (dict(MASTER, recurrence=['RRULE:FREQ=MONTHLY;BYDAY=1SU']),
                    dict(MASTER, recurrence=[RULE, 'EXDATE;VALUE=DATE:20260305'])):
            self.seed(row)
            with self.assertRaisesRegex(GoogleApiError, '웹'):
                await self.editor(index=1 if len(row['recurrence']) > 1 else 0)
        self.seed(MASTER, CANCEL)
        with self.assertRaisesRegex(GoogleApiError, '웹'):
            await self.editor('all')
        self.seed(MASTER)
        self.changes = [MOVED]
        with self.assertRaisesRegex(GoogleApiError, '웹'):
            await (await self.editor()).save(DRAFT)
        self.assertFalse(self.writes())

    async def test_external_notifications_guests_and_unsafe_fields_are_blocked(self):
        for extra in (dict(attendees=[{}]), dict(reminders={'overrides': [{'method': 'email'}]}),
                      dict(visibility='private'), dict(extendedProperties={'private': {'key': 'test'}}),
                      dict(attachments=[{}]), dict(conferenceData={}), dict(locked=True)):
            self.remote['parent'] = dict(MASTER, **extra)
            with self.assertRaisesRegex(GoogleApiError, '웹'):
                await (await self.editor()).save(DRAFT)
        self.metadata = dict(CALENDAR, defaultReminders=[{'method': 'email'}])
        with self.assertRaisesRegex(GoogleApiError, '웹'):
            await (await self.editor('all')).delete(confirmed=True)
        self.assertFalse(self.writes())
