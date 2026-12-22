"""Computes which desk to book and for which date/time window.

All wall-clock reasoning happens in the configured local timezone (see
`config.AppConfig`) so the booking window is correct across the DST
transition; timestamps are only converted to UTC (and then to Unix epoch
milliseconds, as required by the Deskbird API) at the very end.

Nothing in this module is specific to any one person's desks, timezone, or
schedule -- all of that comes from `config.yaml` (see `config.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

# The scheduled GitHub Actions workflow fires daily, at both 22:01 and 23:01
# UTC, so that whichever one currently equals 00:01 Europe/Amsterdam local
# time (CET in winter, CEST in summer) is always covered. This is the target
# local time a "real" run is expected to happen at; `is_within_run_window`
# below tells the other, wrong-season trigger apart from it.
EXPECTED_RUN_LOCAL_TIME = time(0, 1)

# How many minutes away from EXPECTED_RUN_LOCAL_TIME a run is still accepted
# as "the right trigger" -- generous enough for GitHub Actions' own
# scheduling delay, but comfortably under 60 minutes: the wrong-season cron
# trigger is always exactly 60 minutes off from the correct one.
MAX_SCHEDULE_DRIFT_MINUTES = 45


@dataclass(frozen=True)
class BookingRule:
    weekday: int  # Monday=0 ... Sunday=6 (datetime.date.weekday() convention)
    desk_name: str
    zone_item_id: int
    start_time: time
    end_time: time


@dataclass(frozen=True)
class BookingWindow:
    reservation_date: date
    start_utc_ms: int
    end_utc_ms: int


def next_date_for_weekday(from_date: date, weekday: int) -> date:
    """Return the next date on which `weekday` falls, strictly after `from_date`.

    If `from_date` itself already falls on `weekday`, this returns exactly
    7 days later, matching the "book one week ahead" scheduling requirement.
    """
    days_ahead = (weekday - from_date.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return from_date + timedelta(days=days_ahead)


def compute_booking_window(rule: BookingRule, now: datetime, tz: ZoneInfo) -> BookingWindow:
    """Compute the reservation date and UTC booking window for `rule`.

    `now` must be timezone-aware; it is converted to `tz` before any date
    arithmetic so the correct local calendar date is used regardless of the
    timezone the caller passed `now` in (e.g. UTC from a GitHub Actions
    runner).
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    local_now = now.astimezone(tz)
    reservation_date = next_date_for_weekday(local_now.date(), rule.weekday)

    start_local = datetime.combine(reservation_date, rule.start_time, tzinfo=tz)
    end_local = datetime.combine(reservation_date, rule.end_time, tzinfo=tz)

    return BookingWindow(
        reservation_date=reservation_date,
        start_utc_ms=int(start_local.timestamp() * 1000),
        end_utc_ms=int(end_local.timestamp() * 1000),
    )


def _local_time_drift_minutes(local_now: datetime, expected: time) -> float:
    """Signed minutes from `local_now`'s time-of-day to `expected`, wrapped
    into (-720, 720] so a time just before midnight is correctly treated as
    close to a target just after midnight."""
    minutes_now = local_now.hour * 60 + local_now.minute + local_now.second / 60
    minutes_expected = expected.hour * 60 + expected.minute
    diff = minutes_now - minutes_expected
    return (diff + 720) % 1440 - 720


def is_within_run_window(
    local_now: datetime,
    expected: time = EXPECTED_RUN_LOCAL_TIME,
    max_drift_minutes: float = MAX_SCHEDULE_DRIFT_MINUTES,
) -> bool:
    """True when `local_now` is close enough to `expected` local time to be
    the intended scheduled run, rather than the other DST-covering cron
    trigger (which always lands exactly 60 minutes off, same local weekday
    or not)."""
    return abs(_local_time_drift_minutes(local_now, expected)) <= max_drift_minutes
