import pytest
import requests
import responses

from deskbird_automation.deskbird_client import (
    DeskbirdApiError,
    DeskbirdAuthError,
    DeskbirdBookingRejected,
    DeskbirdClient,
)

BASE_URL = "https://api.deskbird.com"
BOOKINGS_URL = f"{BASE_URL}/v1.2/bookings"


def _client() -> DeskbirdClient:
    return DeskbirdClient(base_url=BASE_URL)


@responses.activate
def test_create_booking_success():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        json={
            "successfulBookings": [
                {"zoneItemId": 1090573, "status": "accepted", "id": "booking-1"}
            ]
        },
        status=200,
    )

    confirmation = _client().create_booking(
        id_token="id-token", zone_item_id=1090573, start_utc_ms=1000, end_utc_ms=2000
    )

    assert confirmation.zone_item_id == 1090573
    assert confirmation.status == "accepted"
    assert confirmation.booking_id == "booking-1"

    sent = responses.calls[0].request
    assert sent.headers["Authorization"] == "Bearer id-token"
    import json

    sent_body = json.loads(sent.body)
    assert sent_body == {
        "bookings": [
            {
                "bookingStartTime": 1000,
                "bookingEndTime": 2000,
                "isAnonymous": False,
                "zoneItemId": 1090573,
            }
        ]
    }


@responses.activate
def test_create_booking_desk_not_in_successful_list_is_rejected():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        json={"successfulBookings": []},
        status=200,
    )

    with pytest.raises(DeskbirdBookingRejected):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_non_accepted_status_is_rejected():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        json={"successfulBookings": [{"zoneItemId": 1090573, "status": "pending"}]},
        status=200,
    )

    with pytest.raises(DeskbirdBookingRejected):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_http_4xx_is_rejected_with_payload():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        json={"message": "Zone item already booked"},
        status=409,
    )

    with pytest.raises(DeskbirdBookingRejected) as exc_info:
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)

    assert exc_info.value.raw_response == {"message": "Zone item already booked"}


@responses.activate
def test_create_booking_401_raises_auth_error():
    responses.add(responses.POST, BOOKINGS_URL, json={}, status=401)

    with pytest.raises(DeskbirdAuthError):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_500_raises_api_error():
    responses.add(responses.POST, BOOKINGS_URL, json={}, status=500)

    with pytest.raises(DeskbirdApiError):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_network_error_raises_api_error():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        body=requests.exceptions.ConnectionError("boom"),
    )

    with pytest.raises(DeskbirdApiError):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_non_json_response_raises_api_error():
    responses.add(responses.POST, BOOKINGS_URL, body="not json", status=200)

    with pytest.raises(DeskbirdApiError):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)


@responses.activate
def test_create_booking_only_matches_requested_zone_item():
    responses.add(
        responses.POST,
        BOOKINGS_URL,
        json={"successfulBookings": [{"zoneItemId": 9999999, "status": "accepted"}]},
        status=200,
    )

    with pytest.raises(DeskbirdBookingRejected):
        _client().create_booking(id_token="t", zone_item_id=1090573, start_utc_ms=1, end_utc_ms=2)
