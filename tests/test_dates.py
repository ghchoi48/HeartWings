from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core.dates import KST, current_school_year, school_year, today_kst


class DatesTest(TestCase):
    def test_school_year_boundaries(self):
        for day, expected in (
            (date(2023, 2, 28), 2022),
            (date(2024, 2, 29), 2023),
            (date(2024, 3, 1), 2024),
            (date(2024, 12, 31), 2024),
            (date(2025, 1, 1), 2024),
        ):
            with self.subTest(day=day):
                self.assertEqual(school_year(day), expected)

    def test_school_year_changes_at_korean_midnight(self):
        self.assertEqual(KST.utcoffset(None), timedelta(hours=9))
        with patch('maeumnarae.core.dates.datetime') as clock:
            for hour, expected_day, year in (
                (14, date(2024, 2, 29), 2023),
                (15, date(2024, 3, 1), 2024),
            ):
                with self.subTest(utc_hour=hour):
                    instant = datetime(2024, 2, 29, hour, tzinfo=timezone.utc)
                    clock.now.side_effect = instant.astimezone
                    self.assertEqual(today_kst(), expected_day)
                    clock.now.assert_called_with(KST)
                    self.assertEqual(current_school_year(), year)
