"""Computes which desk to book and for which date/time window.

All wall-clock reasoning happens in Europe/Amsterdam local time so that the
07:00-19:00 booking window is correct across the DST transition; timestamps
are only converted to UTC (and then to Unix epoch milliseconds, as required
by the Deskbird API) at the very end.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Amsterdam")
BOOKING_START_TIME = time(7, 0)
BOOKING_END_TIME = time(19, 0)


@dataclass(frozen=True)
class BookingRule:
    weekday: int  # Monday=0 ... Sunday=6 (datetime.date.weekday() convention)
    desk_name: str
    zone_item_id: int


# Fixed schedule from the automation spec: Tuesday -> Desk 4.07D, Friday -> Desk 4.14D.
BOOKING_RULES: tuple[BookingRule, ...] = (
    BookingRule(weekday=1, desk_name="Desk 4.07D", zone_item_id=1090573),  # Tuesday
    BookingRule(weekday=4, desk_name="Desk 4.14D", zone_item_id=1090577),  # Friday
)


@dataclass(frozen=True)
class BookingWindow:
    reservation_date: date
    start_utc_ms: int
    end_utc_ms: int


def next_date_for_weekday(from_date: date, weekday: int) -> date:
    """Return the next date on which `weekday` falls, strictly after `from_date`.

    If `from_date` itself already falls on `weekday`, this returns exactly
    7 days later, matching the "book one week ahead" requirement for the
    Tuesday/Friday scheduled runs.
    """
    days_ahead = (weekday - from_date.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return from_date + timedelta(days=days_ahead)


def compute_booking_window(rule: BookingRule, now: datetime) -> BookingWindow:
    """Compute the reservation date and UTC booking window for `rule`.

    `now` must be timezone-aware; it is converted to Europe/Amsterdam before
    any date arithmetic so the correct local calendar date is used regardless
    of the timezone the caller passed `now` in (e.g. UTC from a GitHub
    Actions runner).
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    local_now = now.astimezone(TIMEZONE)
    reservation_date = next_date_for_weekday(local_now.date(), rule.weekday)

    start_local = datetime.combine(reservation_date, BOOKING_START_TIME, tzinfo=TIMEZONE)
    end_local = datetime.combine(reservation_date, BOOKING_END_TIME, tzinfo=TIMEZONE)

    return BookingWindow(
        reservation_date=reservation_date,
        start_utc_ms=int(start_local.timestamp() * 1000),
        end_utc_ms=int(end_local.timestamp() * 1000),
    )
