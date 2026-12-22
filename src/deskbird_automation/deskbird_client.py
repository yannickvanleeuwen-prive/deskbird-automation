"""Thin client for the Deskbird bookings API.

Only the single endpoint confirmed via a HAR recording of the Deskbird web
app is implemented:

    POST {base_url}/v1.2/bookings
    {"bookings": [{"bookingStartTime": <ms>, "bookingEndTime": <ms>,
                   "isAnonymous": false, "zoneItemId": <int>}]}

Deskbird exposes no confirmed endpoint for checking a desk's availability or
listing existing bookings ahead of time (none was captured in the available
HAR data), so this client deliberately does not invent one. Availability is
instead inferred from this same endpoint's own response: Deskbird evaluates
the request synchronously and reports per-booking outcomes in
`successfulBookings`, which this client treats as both the availability
check and the booking confirmation in a single call. If a desk you are
booking is unavailable, verify by capturing the Network request/response
Deskbird makes when you try to book an already-taken desk in the web app,
and adjust `_find_outcome`/`ACCEPTED_STATUSES` below to match the real shape.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

BOOKINGS_PATH = "/v1.2/bookings"

# Status values on a `successfulBookings` entry that this client treats as a
# confirmed booking. Only "accepted" has been directly observed; the others
# are plausible synonyms kept here for resilience and should be trimmed or
# extended once more real responses have been observed.
ACCEPTED_STATUSES = {"accepted", "confirmed"}


class DeskbirdApiError(Exception):
    """A transient or unexpected API/network failure. Safe to retry."""


class DeskbirdAuthError(Exception):
    """The Deskbird API rejected the ID token (expired/invalid). Callers
    should refresh the Firebase token and may retry once."""


class DeskbirdBookingRejected(Exception):
    """Deskbird did not confirm the requested booking (e.g. the desk is
    already taken, or the request was otherwise rejected). Not retryable,
    and must not trigger booking a different desk."""

    def __init__(self, message: str, raw_response: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.raw_response = raw_response


@dataclass(frozen=True)
class BookingConfirmation:
    zone_item_id: int
    status: str
    booking_id: Optional[str]
    raw_entry: dict[str, Any]


class DeskbirdClient:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: int = 15,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._session = session or requests.Session()

    def create_booking(
        self,
        id_token: str,
        zone_item_id: int,
        start_utc_ms: int,
        end_utc_ms: int,
        is_anonymous: bool = False,
    ) -> BookingConfirmation:
        url = f"{self._base_url}{BOOKINGS_PATH}"
        body = {
            "bookings": [
                {
                    "bookingStartTime": start_utc_ms,
                    "bookingEndTime": end_utc_ms,
                    "isAnonymous": is_anonymous,
                    "zoneItemId": zone_item_id,
                }
            ]
        }

        logger.info("Requesting Deskbird booking for zoneItemId=%s", zone_item_id)

        try:
            response = self._session.post(
                url,
                json=body,
                headers={"Authorization": f"Bearer {id_token}"},
                timeout=self._timeout_seconds,
            )
        except requests.RequestException as exc:
            raise DeskbirdApiError(f"Network error while creating booking: {exc}") from exc

        if response.status_code in (401, 403):
            raise DeskbirdAuthError(
                f"Deskbird rejected the ID token (HTTP {response.status_code})"
            )

        if response.status_code >= 500:
            raise DeskbirdApiError(f"Deskbird returned a server error (HTTP {response.status_code})")

        try:
            payload = response.json()
        except ValueError as exc:
            raise DeskbirdApiError("Deskbird booking response was not valid JSON") from exc

        if response.status_code >= 400:
            raise DeskbirdBookingRejected(
                f"Deskbird rejected the booking request (HTTP {response.status_code}): "
                f"{_summarize(payload)}",
                raw_response=payload,
            )

        return self._parse_confirmation(zone_item_id, payload)

    def _parse_confirmation(self, zone_item_id: int, payload: dict[str, Any]) -> BookingConfirmation:
        successful = payload.get("successfulBookings") or []
        entry = _find_entry_for_zone(successful, zone_item_id)

        if entry is None:
            raise DeskbirdBookingRejected(
                f"Deskbird did not confirm a booking for zoneItemId={zone_item_id}: "
                f"{_summarize(payload)}",
                raw_response=payload,
            )

        status = str(entry.get("status") or entry.get("bookingStatus") or "").lower()
        if status not in ACCEPTED_STATUSES:
            raise DeskbirdBookingRejected(
                f"Deskbird returned a non-accepted status '{status}' for zoneItemId={zone_item_id}",
                raw_response=payload,
            )

        return BookingConfirmation(
            zone_item_id=zone_item_id,
            status=status,
            booking_id=entry.get("id") or entry.get("bookingId"),
            raw_entry=entry,
        )


def _find_entry_for_zone(entries: list[dict[str, Any]], zone_item_id: int) -> Optional[dict[str, Any]]:
    for entry in entries:
        if int(entry.get("zoneItemId", -1)) == zone_item_id:
            return entry
    return None


def _summarize(payload: Any, limit: int = 300) -> str:
    text = str(payload)
    return text if len(text) <= limit else text[:limit] + "..."
