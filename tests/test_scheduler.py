from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from deskbird_automation.scheduler import (
    BookingRule,
    compute_booking_window,
    is_within_run_window,
    next_date_for_weekday,
)

TIMEZONE = ZoneInfo("Europe/Amsterdam")

TUESDAY_RULE = BookingRule(
    weekday=1, desk_name="Desk A", zone_item_id=1090573, start_time=time(7, 0), end_time=time(19, 0)
)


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
        compute_booking_window(TUESDAY_RULE, naive_now, TIMEZONE)


def test_compute_booking_window_winter_cet_offset():
    # 2026-01-06 00:01 Amsterdam time (CET, UTC+1), a Tuesday.
    now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now, TIMEZONE)

    assert window.reservation_date == date(2026, 1, 13)

    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    end_utc = datetime.fromtimestamp(window.end_utc_ms / 1000, tz=timezone.utc)

    # 07:00 CET == 06:00 UTC, 19:00 CET == 18:00 UTC.
    assert start_utc == datetime(2026, 1, 13, 6, 0, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 1, 13, 18, 0, tzinfo=timezone.utc)


def test_compute_booking_window_summer_cest_offset():
    # 2026-07-07 00:01 Amsterdam time (CEST, UTC+2), a Tuesday.
    now = datetime(2026, 7, 7, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now, TIMEZONE)

    assert window.reservation_date == date(2026, 7, 14)

    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    end_utc = datetime.fromtimestamp(window.end_utc_ms / 1000, tz=timezone.utc)

    # 07:00 CEST == 05:00 UTC, 19:00 CEST == 17:00 UTC.
    assert start_utc == datetime(2026, 7, 14, 5, 0, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 7, 14, 17, 0, tzinfo=timezone.utc)


def test_compute_booking_window_timestamps_are_milliseconds():
    now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    window = compute_booking_window(TUESDAY_RULE, now, TIMEZONE)

    assert isinstance(window.start_utc_ms, int)
    assert isinstance(window.end_utc_ms, int)
    # 12 hour booking window == 12 * 3600 * 1000 ms (no DST change within one day).
    assert window.end_utc_ms - window.start_utc_ms == 12 * 3600 * 1000


def test_compute_booking_window_accepts_utc_now_from_github_actions_runner():
    # A GitHub Actions cron fires in UTC; verify local-date conversion is correct
    # even when `now` arrives already in UTC rather than Europe/Amsterdam.
    utc_now = datetime(2026, 1, 5, 23, 5, tzinfo=timezone.utc)  # 2026-01-06 00:05 CET
    window = compute_booking_window(TUESDAY_RULE, utc_now, TIMEZONE)

    assert window.reservation_date == date(2026, 1, 13)


def test_compute_booking_window_uses_rule_specific_times():
    rule = BookingRule(
        weekday=1, desk_name="Desk B", zone_item_id=42, start_time=time(9, 30), end_time=time(17, 15)
    )
    now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)

    window = compute_booking_window(rule, now, TIMEZONE)

    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    end_utc = datetime.fromtimestamp(window.end_utc_ms / 1000, tz=timezone.utc)
    assert start_utc == datetime(2026, 1, 13, 8, 30, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 1, 13, 16, 15, tzinfo=timezone.utc)


def test_compute_booking_window_uses_passed_in_timezone():
    rule = BookingRule(
        weekday=1, desk_name="Desk C", zone_item_id=42, start_time=time(7, 0), end_time=time(19, 0)
    )
    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 1, 6, 0, 1, tzinfo=berlin)

    window = compute_booking_window(rule, now, berlin)

    # Europe/Berlin has the same CET/CEST offsets as Europe/Amsterdam.
    start_utc = datetime.fromtimestamp(window.start_utc_ms / 1000, tz=timezone.utc)
    assert start_utc == datetime(2026, 1, 13, 6, 0, tzinfo=timezone.utc)


# --- is_within_run_window: distinguishes the correct DST cron trigger from the other one ---


def test_is_within_run_window_true_at_exact_expected_time():
    local_now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    assert is_within_run_window(local_now) is True


def test_is_within_run_window_false_one_hour_early():
    # The "wrong season" trigger landing on the previous local day (winter case).
    local_now = datetime(2026, 1, 5, 23, 1, tzinfo=TIMEZONE)
    assert is_within_run_window(local_now) is False


def test_is_within_run_window_false_one_hour_late():
    # The "wrong season" trigger landing on the same local day (summer case).
    local_now = datetime(2026, 1, 6, 1, 1, tzinfo=TIMEZONE)
    assert is_within_run_window(local_now) is False


def test_is_within_run_window_true_within_tolerance_for_actions_delay():
    local_now = datetime(2026, 1, 6, 0, 40, tzinfo=TIMEZONE)  # 39 minutes late
    assert is_within_run_window(local_now) is True


def test_is_within_run_window_false_just_outside_tolerance():
    local_now = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
    assert is_within_run_window(local_now, max_drift_minutes=10) is True
    late_now = datetime(2026, 1, 6, 0, 12, tzinfo=TIMEZONE)
    assert is_within_run_window(late_now, max_drift_minutes=10) is False


def test_is_within_run_window_handles_midnight_wraparound():
    # 23:50 the day before midnight is 11 minutes before 00:01 -- close enough.
    local_now = datetime(2026, 1, 5, 23, 50, tzinfo=TIMEZONE)
    assert is_within_run_window(local_now) is True
