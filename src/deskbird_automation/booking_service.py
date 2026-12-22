"""Orchestrates one booking attempt: idempotency check, authentication,
the Deskbird booking call with retry/backoff, state recording, and all
notification triggers described in the automation spec.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional

from .auth import AuthenticationError, FirebaseAuthClient
from .config import Config
from .deskbird_client import (
    BookingConfirmation,
    DeskbirdApiError,
    DeskbirdAuthError,
    DeskbirdBookingRejected,
    DeskbirdClient,
)
from .notifications import Notifier
from .scheduler import TIMEZONE, BookingRule, compute_booking_window
from .state import StateStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BookingOutcome:
    rule: BookingRule
    reservation_date: date
    status: str  # "booked" | "skipped_already_booked" | "skipped_wrong_window" | "dry_run" | "desk_unavailable" | "failed"
    detail: str
    booking_id: Optional[str] = None


class BookingService:
    def __init__(
        self,
        config: Config,
        auth_client: FirebaseAuthClient,
        deskbird_client: DeskbirdClient,
        state_store: StateStore,
        notifier: Notifier,
        now: Optional[datetime] = None,
        backoff_base_seconds: float = 1.0,
        enforce_local_weekday: bool = True,
    ) -> None:
        self._config = config
        self._auth_client = auth_client
        self._deskbird_client = deskbird_client
        self._state_store = state_store
        self._notifier = notifier
        self._now = now or datetime.now(timezone.utc)
        self._backoff_base_seconds = backoff_base_seconds
        self._enforce_local_weekday = enforce_local_weekday

    def run(self, rule: BookingRule) -> BookingOutcome:
        window = compute_booking_window(rule, self._now)

        if self._enforce_local_weekday:
            local_now = self._now.astimezone(TIMEZONE)
            if local_now.weekday() != rule.weekday:
                # GitHub Actions cron runs in UTC, so each rule is scheduled with two
                # triggers (CET and CEST) to hit 00:01 Europe/Amsterdam year-round.
                # Whichever trigger fires on the "wrong" local weekday for the current
                # season is a no-op here; the correctly-timed trigger does the booking.
                logger.info(
                    "Skipping %s: local Europe/Amsterdam time %s falls on weekday %s, "
                    "not the expected %s (likely the other DST cron trigger)",
                    rule.desk_name,
                    local_now.isoformat(),
                    local_now.weekday(),
                    rule.weekday,
                )
                return BookingOutcome(
                    rule=rule,
                    reservation_date=window.reservation_date,
                    status="skipped_wrong_window",
                    detail="Local weekday did not match the rule; the other DST cron trigger handles this run.",
                )

        if self._state_store.is_already_booked(rule.desk_name, window.reservation_date):
            logger.info(
                "Skipping %s on %s: already recorded as booked", rule.desk_name, window.reservation_date
            )
            return BookingOutcome(
                rule=rule,
                reservation_date=window.reservation_date,
                status="skipped_already_booked",
                detail="A previous run already booked this desk for this date.",
            )

        if self._config.dry_run:
            logger.info(
                "DRY_RUN active: would book %s (zoneItemId=%s) for %s 07:00-19:00",
                rule.desk_name,
                rule.zone_item_id,
                window.reservation_date,
            )
            return BookingOutcome(
                rule=rule,
                reservation_date=window.reservation_date,
                status="dry_run",
                detail="DRY_RUN=true: no booking was created.",
            )

        try:
            confirmation = self._attempt_booking_with_retries(rule, window.start_utc_ms, window.end_utc_ms)
        except DeskbirdBookingRejected as exc:
            logger.warning("Booking rejected for %s on %s: %s", rule.desk_name, window.reservation_date, exc)
            self._notifier.notify_desk_unavailable(rule, window.reservation_date, str(exc))
            return BookingOutcome(
                rule=rule,
                reservation_date=window.reservation_date,
                status="desk_unavailable",
                detail=str(exc),
            )
        except AuthenticationError as exc:
            logger.error("Authentication failed: %s", exc)
            self._notifier.notify_authentication_failure(rule, window.reservation_date, str(exc))
            return BookingOutcome(
                rule=rule,
                reservation_date=window.reservation_date,
                status="failed",
                detail=f"Authentication failure: {exc}",
            )
        except DeskbirdApiError as exc:
            logger.error("Deskbird API failure after retries: %s", exc)
            self._notifier.notify_api_failure(rule, window.reservation_date, str(exc))
            return BookingOutcome(
                rule=rule,
                reservation_date=window.reservation_date,
                status="failed",
                detail=f"API failure: {exc}",
            )

        self._state_store.mark_booked(
            rule.desk_name,
            window.reservation_date,
            confirmation.booking_id,
            booked_at_iso=self._now.isoformat(),
        )
        self._notifier.notify_success(rule, window.reservation_date, confirmation)

        if self._auth_client.refresh_token_rotated:
            logger.info("Firebase refresh token was rotated this run (value not logged).")
            self._notifier.notify_refresh_token_rotated()

        return BookingOutcome(
            rule=rule,
            reservation_date=window.reservation_date,
            status="booked",
            detail="Booking confirmed by Deskbird.",
            booking_id=confirmation.booking_id,
        )

    def _attempt_booking_with_retries(
        self, rule: BookingRule, start_utc_ms: int, end_utc_ms: int
    ) -> BookingConfirmation:
        token_set = self._auth_client.get_id_token()
        last_error: Optional[DeskbirdApiError] = None
        auth_retried = False

        for attempt in range(1, self._config.http_max_retries + 1):
            try:
                return self._deskbird_client.create_booking(
                    id_token=token_set.id_token,
                    zone_item_id=rule.zone_item_id,
                    start_utc_ms=start_utc_ms,
                    end_utc_ms=end_utc_ms,
                )
            except DeskbirdAuthError as exc:
                if auth_retried:
                    raise AuthenticationError(
                        "Deskbird rejected the ID token even after a forced refresh"
                    ) from exc
                auth_retried = True
                token_set = self._auth_client.get_id_token(force_refresh=True)
                continue
            except DeskbirdApiError as exc:
                last_error = exc
                if attempt == self._config.http_max_retries:
                    break
                sleep_seconds = self._backoff_base_seconds * (2 ** (attempt - 1))
                logger.warning(
                    "Deskbird API error on attempt %s/%s: %s. Retrying in %.1fs",
                    attempt,
                    self._config.http_max_retries,
                    exc,
                    sleep_seconds,
                )
                time.sleep(sleep_seconds)

        assert last_error is not None
        raise last_error
