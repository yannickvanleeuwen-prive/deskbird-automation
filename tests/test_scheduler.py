from datetime import date, datetime, timezone

from deskbird_automation.scheduler import (
    BOOKING_RULES,
    TIMEZONE,
    BookingRule,
    compute_booking_window,
    next_date_for_weekday,
)

TUESDAY_RULE = BOOKING_RULES[0]
FRIDAY_RULE = BOOKING_RULES[1]


def test_booking_rules_match_spec():
    assert TUESDAY_RULE.weekday == 1  # Tuesday
    assert TUESDAY_RULE.zone_item_id == 1090573
    assert FRIDAY_RULE.weekday == 4  # Friday
    assert FRIDAY_RULE.zone_item_id == 1090577


def test_next_date_for_weekday_same_day_jumps_one_week():
    # 2026-01-06 is a Tuesday (ISO: year 2026, week 2, weekday 2).
    a_tuesday = date.fromisocalendar(2026, 2, 2)
    assert a_tuesday.weekday() == 1

    result = next_date_for_weekday(a_tuesday, weekday=1)

    assert (result - a_tuesday).days == 7
    assert result.weekday() == 1


def test_next_date_for_weekday_other_day_gives_nearest_occurrence():
    a_monday = date.fromisocalendar(2026, 2, 1)
    assert a_monday.weekday() == 0

    result = next_date_for_weekday(a_monday, weekday=1)  # next Tuesday

    assert (result - a_monday).days == 1
    assert result.weekday() == 1


def test_compute_booking_window_requires_tz_aware_now():
    import pytest

    naive_now = datetime(2026, 1, 6, 0, 1)
    with pytest.raises(ValueError):
        compute_booking_window(TUESDAY_RULE, naive_now)


def test_compute_booking_window_winter_cet_offset():
    # 2026-01-06 00:01 Amsterdam time (CET, UTC+1), a Tuesday.
    now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now)

    assert window.reservation_date == date(2026, 1, 13)

    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    end_utc = datetime.fromtimestamp(window.end_utc_ms / 1000, tz=timezone.utc)

    # 07:00 CET == 06:00 UTC, 19:00 CET == 18:00 UTC.
    assert start_utc == datetime(2026, 1, 13, 6, 0, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 1, 13, 18, 0, tzinfo=timezone.utc)


def test_compute_booking_window_summer_cest_offset():
    # 2026-07-07 00:01 Amsterdam time (CEST, UTC+2), a Tuesday.
    now = datetime(2026, 7, 7, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now)

    assert window.reservation_date == date(2026, 7, 14)

    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    end_utc = datetime.fromtimestamp(window.end_utc_ms / 1000, tz=timezone.utc)

    # 07:00 CEST == 05:00 UTC, 19:00 CEST == 17:00 UTC.
    assert start_utc == datetime(2026, 7, 14, 5, 0, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 7, 14, 17, 0, tzinfo=timezone.utc)


def test_compute_booking_window_timestamps_are_milliseconds():
    now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now)

    assert isinstance(window.start_utc_ms, int)
    assert isinstance(window.end_utc_ms, int)
    # 12 hour booking window == 12 * 3600 * 1000 ms (no DST change within one day).
    assert window.end_utc_ms - window.start_utc_ms == 12 * 3600 * 1000


def test_compute_booking_window_accepts_utc_now_from_github_actions_runner():
    # A GitHub Actions cron fires in UTC; verify local-date conversion is correct
    # even when `now` arrives already in UTC rather than Europe/Amsterdam.
    utc_now = datetime(2026, 1, 5, 23, 5, tzinfo=timezone.utc)  # 2026-01-06 00:05 CET
    window = compute_booking_window(TUESDAY_RULE, utc_now)

    assert window.reservation_date == date(2026, 1, 13)
