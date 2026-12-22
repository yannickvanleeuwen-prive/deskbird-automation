from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from deskbird_automation.auth import AuthenticationError, TokenSet
from deskbird_automation.booking_service import BookingService
from deskbird_automation.config import Config
from deskbird_automation.deskbird_client import (
    BookingConfirmation,
    DeskbirdApiError,
    DeskbirdAuthError,
    DeskbirdBookingRejected,
)
from deskbird_automation.scheduler import BOOKING_RULES, TIMEZONE

RULE = BOOKING_RULES[0]  # Tuesday
NOW = datetime(2026, 1, 6, 0, 1, tzinfo=TIMEZONE)
EXPECTED_RESERVATION_DATE = date(2026, 1, 13)


def _config(**overrides) -> Config:
    env = {
        "FIREBASE_API_KEY": "key",
        "DESKBIRD_FIREBASE_REFRESH_TOKEN": "token",
        "DRY_RUN": "false",
        "DESKBIRD_HTTP_MAX_RETRIES": "3",
    }
    env.update(overrides)
    return Config.from_env(env)


def _token_set(refresh_token="token") -> TokenSet:
    return TokenSet(id_token="id-token", refresh_token=refresh_token, user_id="u1", expires_in_seconds=3600)


def _service(config, auth_client=None, deskbird_client=None, state_store=None, notifier=None):
    auth_client = auth_client or MagicMock()
    auth_client.get_id_token.return_value = _token_set()
    auth_client.refresh_token_rotated = False

    deskbird_client = deskbird_client or MagicMock()
    state_store = state_store or MagicMock()
    state_store.is_already_booked.return_value = False
    notifier = notifier or MagicMock()

    service = BookingService(
        config=config,
        auth_client=auth_client,
        deskbird_client=deskbird_client,
        state_store=state_store,
        notifier=notifier,
        now=NOW,
        backoff_base_seconds=0,
    )
    return service, auth_client, deskbird_client, state_store, notifier


def test_dry_run_does_not_call_client_or_state():
    config = _config(DRY_RUN="true")
    service, auth_client, deskbird_client, state_store, notifier = _service(config)

    outcome = service.run(RULE)

    assert outcome.status == "dry_run"
    assert outcome.reservation_date == EXPECTED_RESERVATION_DATE
    deskbird_client.create_booking.assert_not_called()
    state_store.mark_booked.assert_not_called()
    notifier.notify_success.assert_not_called()


def test_skips_when_already_booked():
    config = _config()
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    state_store.is_already_booked.return_value = True

    outcome = service.run(RULE)

    assert outcome.status == "skipped_already_booked"
    deskbird_client.create_booking.assert_not_called()


def test_successful_booking_marks_state_and_notifies():
    config = _config()
    confirmation = BookingConfirmation(
        zone_item_id=RULE.zone_item_id, status="accepted", booking_id="b-1", raw_entry={}
    )
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.return_value = confirmation

    outcome = service.run(RULE)

    assert outcome.status == "booked"
    assert outcome.booking_id == "b-1"
    state_store.mark_booked.assert_called_once_with(
        RULE.desk_name, EXPECTED_RESERVATION_DATE, "b-1", booked_at_iso=NOW.isoformat()
    )
    notifier.notify_success.assert_called_once()
    notifier.notify_refresh_token_rotated.assert_not_called()


def test_rejected_booking_notifies_unavailable_and_does_not_retry():
    config = _config()
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.side_effect = DeskbirdBookingRejected("desk taken")

    outcome = service.run(RULE)

    assert outcome.status == "desk_unavailable"
    assert deskbird_client.create_booking.call_count == 1
    notifier.notify_desk_unavailable.assert_called_once()
    state_store.mark_booked.assert_not_called()


def test_api_error_retries_then_fails_and_notifies():
    config = _config(DESKBIRD_HTTP_MAX_RETRIES="3")
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.side_effect = DeskbirdApiError("boom")

    outcome = service.run(RULE)

    assert outcome.status == "failed"
    assert deskbird_client.create_booking.call_count == 3
    notifier.notify_api_failure.assert_called_once()


def test_api_error_then_success_on_retry():
    config = _config(DESKBIRD_HTTP_MAX_RETRIES="3")
    confirmation = BookingConfirmation(
        zone_item_id=RULE.zone_item_id, status="accepted", booking_id="b-2", raw_entry={}
    )
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.side_effect = [DeskbirdApiError("transient"), confirmation]

    outcome = service.run(RULE)

    assert outcome.status == "booked"
    assert deskbird_client.create_booking.call_count == 2


def test_auth_error_forces_refresh_and_retries_once():
    config = _config()
    confirmation = BookingConfirmation(
        zone_item_id=RULE.zone_item_id, status="accepted", booking_id="b-3", raw_entry={}
    )
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.side_effect = [DeskbirdAuthError("expired"), confirmation]

    outcome = service.run(RULE)

    assert outcome.status == "booked"
    auth_client.get_id_token.assert_any_call(force_refresh=True)


def test_auth_error_twice_raises_and_notifies():
    config = _config()
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.side_effect = DeskbirdAuthError("still invalid")

    outcome = service.run(RULE)

    assert outcome.status == "failed"
    assert "Authentication failure" in outcome.detail
    notifier.notify_authentication_failure.assert_called_once()


def test_wrong_local_weekday_is_skipped_when_guard_enabled():
    config = _config()
    wrong_day_now = datetime(2026, 1, 5, 23, 1, tzinfo=TIMEZONE)  # Monday 23:01 local
    auth_client = MagicMock()
    deskbird_client = MagicMock()
    state_store = MagicMock()
    state_store.is_already_booked.return_value = False
    notifier = MagicMock()

    service = BookingService(
        config=config,
        auth_client=auth_client,
        deskbird_client=deskbird_client,
        state_store=state_store,
        notifier=notifier,
        now=wrong_day_now,
        backoff_base_seconds=0,
        enforce_local_weekday=True,
    )

    outcome = service.run(RULE)

    assert outcome.status == "skipped_wrong_window"
    deskbird_client.create_booking.assert_not_called()
    state_store.is_already_booked.assert_not_called()


def test_wrong_local_weekday_is_allowed_when_guard_disabled():
    config = _config(DRY_RUN="true")
    wrong_day_now = datetime(2026, 1, 5, 23, 1, tzinfo=TIMEZONE)  # Monday 23:01 local
    auth_client = MagicMock()
    deskbird_client = MagicMock()
    state_store = MagicMock()
    state_store.is_already_booked.return_value = False
    notifier = MagicMock()

    service = BookingService(
        config=config,
        auth_client=auth_client,
        deskbird_client=deskbird_client,
        state_store=state_store,
        notifier=notifier,
        now=wrong_day_now,
        backoff_base_seconds=0,
        enforce_local_weekday=False,
    )

    outcome = service.run(RULE)

    assert outcome.status == "dry_run"


def test_refresh_token_rotation_triggers_notification():
    config = _config()
    confirmation = BookingConfirmation(
        zone_item_id=RULE.zone_item_id, status="accepted", booking_id="b-4", raw_entry={}
    )
    service, auth_client, deskbird_client, state_store, notifier = _service(config)
    deskbird_client.create_booking.return_value = confirmation
    auth_client.refresh_token_rotated = True

    service.run(RULE)

    notifier.notify_refresh_token_rotated.assert_called_once_with()
