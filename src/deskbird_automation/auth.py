"""Firebase Authentication token refresh for the Deskbird automation.

Deskbird uses Firebase Authentication. The refresh endpoint and its request
fields (`grant_type=refresh_token`, `refresh_token`) were observed directly in
a HAR recording of the Deskbird web app; the response field names
(`id_token`, `refresh_token`, `user_id`, `expires_in`) follow Google's public
Firebase Auth REST API contract for this endpoint
(https://firebase.google.com/docs/reference/rest/auth#section-refresh-token),
which does not require a browser and works unattended, so this module needs
no browser automation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger(__name__)

FIREBASE_REFRESH_URL = "https://securetoken.googleapis.com/v1/token"


class AuthenticationError(Exception):
    """Raised when the Firebase refresh token is invalid, expired, revoked,
    or the refresh call otherwise fails."""


@dataclass(frozen=True)
class TokenSet:
    id_token: str
    refresh_token: str
    user_id: str
    expires_in_seconds: int


def _mask(secret: str) -> str:
    """Redact a secret for logging: never log tokens in full."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}...{secret[-4:]}"


class FirebaseAuthClient:
    """Exchanges a Firebase refresh token for a short-lived ID token.

    One instance is meant to live for the duration of a single automation
    run. It caches the most recently obtained `TokenSet` in memory so that
    repeated calls within the same run reuse the valid ID token instead of
    refreshing again.
    """

    def __init__(
        self,
        api_key: str,
        refresh_token: str,
        timeout_seconds: int = 15,
        session: Optional[requests.Session] = None,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is required")
        if not refresh_token:
            raise ValueError("refresh_token is required")
        self._api_key = api_key
        self._initial_refresh_token = refresh_token
        self._timeout_seconds = timeout_seconds
        self._session = session or requests.Session()
        self._cached_tokens: Optional[TokenSet] = None

    @property
    def refresh_token_rotated(self) -> bool:
        """True once a refresh call has returned a refresh token value that
        differs from the one this client was constructed with.

        Whether Deskbird's Firebase project actually rotates (and
        invalidates the previous) refresh token on each use has not been
        confirmed; this flag lets callers notify the user so the stored
        GitHub secret can be reviewed and updated if needed.
        """
        return (
            self._cached_tokens is not None
            and self._cached_tokens.refresh_token != self._initial_refresh_token
        )

    def get_id_token(self, force_refresh: bool = False) -> TokenSet:
        if self._cached_tokens is not None and not force_refresh:
            return self._cached_tokens
        return self.refresh()

    def refresh(self) -> TokenSet:
        current_refresh_token = (
            self._cached_tokens.refresh_token if self._cached_tokens else self._initial_refresh_token
        )
        logger.info("Refreshing Firebase ID token (refresh_token=%s)", _mask(current_refresh_token))

        try:
            response = self._session.post(
                FIREBASE_REFRESH_URL,
                params={"key": self._api_key},
                data={"grant_type": "refresh_token", "refresh_token": current_refresh_token},
                timeout=self._timeout_seconds,
            )
        except requests.RequestException as exc:
            raise AuthenticationError(f"Network error while refreshing Firebase token: {exc}") from exc

        if response.status_code != 200:
            raise AuthenticationError(
                f"Firebase token refresh failed with HTTP {response.status_code}: "
                f"{_error_snippet(response)}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise AuthenticationError("Firebase token refresh returned a non-JSON response") from exc

        try:
            token_set = TokenSet(
                id_token=payload["id_token"],
                refresh_token=payload["refresh_token"],
                user_id=payload["user_id"],
                expires_in_seconds=int(payload["expires_in"]),
            )
        except (KeyError, ValueError) as exc:
            raise AuthenticationError(f"Unexpected Firebase token response shape: missing {exc}") from exc

        self._cached_tokens = token_set
        logger.info("Firebase ID token refreshed successfully (expires_in=%ss)", token_set.expires_in_seconds)
        return token_set


def _error_snippet(response: requests.Response) -> str:
    """Best-effort, size-limited error detail without ever including token
    values (Firebase error responses do not echo back the submitted
    refresh/ID tokens, only an `error.message` code such as TOKEN_EXPIRED)."""
    try:
        payload = response.json()
        message = payload.get("error", {}).get("message")
        if message:
            return str(message)
    except ValueError:
        pass
    return (response.text or "")[:200]
