import pytest
import requests
import responses

from deskbird_automation.auth import FIREBASE_REFRESH_URL, AuthenticationError, FirebaseAuthClient


def _mock_refresh_success(refresh_token_out="new-refresh-token", id_token="id-token-1"):
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={
            "access_token": "access-1",
            "expires_in": "3600",
            "token_type": "Bearer",
            "refresh_token": refresh_token_out,
            "id_token": id_token,
            "user_id": "user-123",
            "project_id": "deskbird-prod",
        },
        status=200,
    )


@responses.activate
def test_refresh_returns_token_set():
    _mock_refresh_success()
    client = FirebaseAuthClient(api_key="api-key", refresh_token="initial-refresh-token")

    token_set = client.refresh()

    assert token_set.id_token == "id-token-1"
    assert token_set.refresh_token == "new-refresh-token"
    assert token_set.user_id == "user-123"
    assert token_set.expires_in_seconds == 3600

    sent_body = responses.calls[0].request.body
    assert "grant_type=refresh_token" in sent_body
    assert "initial-refresh-token" in sent_body
    assert responses.calls[0].request.params["key"] == "api-key"


@responses.activate
def test_get_id_token_caches_within_run():
    _mock_refresh_success()
    client = FirebaseAuthClient(api_key="api-key", refresh_token="initial-refresh-token")

    first = client.get_id_token()
    second = client.get_id_token()

    assert first is second
    assert len(responses.calls) == 1


@responses.activate
def test_get_id_token_force_refresh_hits_network_again():
    _mock_refresh_success()
    client = FirebaseAuthClient(api_key="api-key", refresh_token="initial-refresh-token")
    client.get_id_token()

    _mock_refresh_success(refresh_token_out="new-refresh-token", id_token="id-token-2")
    second = client.get_id_token(force_refresh=True)

    assert second.id_token == "id-token-2"
    assert len(responses.calls) == 2


@responses.activate
def test_refresh_token_rotated_flag():
    client = FirebaseAuthClient(api_key="api-key", refresh_token="initial-refresh-token")
    assert client.refresh_token_rotated is False

    _mock_refresh_success(refresh_token_out="rotated-token")
    client.refresh()

    assert client.refresh_token_rotated is True


@responses.activate
def test_refresh_token_not_rotated_when_unchanged():
    client = FirebaseAuthClient(api_key="api-key", refresh_token="same-token")
    _mock_refresh_success(refresh_token_out="same-token")

    client.refresh()

    assert client.refresh_token_rotated is False


@responses.activate
def test_refresh_raises_on_invalid_token_error():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={"error": {"code": 400, "message": "TOKEN_EXPIRED"}},
        status=400,
    )
    client = FirebaseAuthClient(api_key="api-key", refresh_token="expired-token")

    with pytest.raises(AuthenticationError, match="TOKEN_EXPIRED"):
        client.refresh()


@responses.activate
def test_refresh_raises_on_network_error():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        body=requests.exceptions.ConnectionError("boom"),
    )
    client = FirebaseAuthClient(api_key="api-key", refresh_token="token")

    with pytest.raises(AuthenticationError):
        client.refresh()


@responses.activate
def test_refresh_raises_on_malformed_response():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={"unexpected": "shape"},
        status=200,
    )
    client = FirebaseAuthClient(api_key="api-key", refresh_token="token")

    with pytest.raises(AuthenticationError, match="Unexpected Firebase token response shape"):
        client.refresh()


def test_constructor_requires_api_key_and_refresh_token():
    with pytest.raises(ValueError):
        FirebaseAuthClient(api_key="", refresh_token="token")
    with pytest.raises(ValueError):
        FirebaseAuthClient(api_key="key", refresh_token="")
