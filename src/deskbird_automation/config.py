"""Environment-based configuration for the Deskbird automation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def _get_bool(value: Optional[str], default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(value: Optional[str], default: int) -> int:
    if value is None or value.strip() == "":
        return default
    return int(value)


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str
    password: str
    from_address: str
    to_address: str

    @property
    def configured(self) -> bool:
        """True when enough SMTP settings are present to attempt sending mail."""
        return bool(self.host and self.from_address and self.to_address)


@dataclass(frozen=True)
class Config:
    firebase_api_key: str
    firebase_refresh_token: str
    deskbird_api_base_url: str
    deskbird_subdomain: str
    http_timeout_seconds: int
    http_max_retries: int
    dry_run: bool
    smtp: SmtpConfig

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        env = env if env is not None else os.environ

        firebase_api_key = env.get("FIREBASE_API_KEY", "").strip()
        firebase_refresh_token = env.get("DESKBIRD_FIREBASE_REFRESH_TOKEN", "").strip()
        if not firebase_api_key:
            raise ConfigError("FIREBASE_API_KEY is required")
        if not firebase_refresh_token:
            raise ConfigError("DESKBIRD_FIREBASE_REFRESH_TOKEN is required")

        smtp = SmtpConfig(
            host=env.get("SMTP_HOST", "").strip(),
            port=_get_int(env.get("SMTP_PORT"), 587),
            username=env.get("SMTP_USERNAME", "").strip(),
            password=env.get("SMTP_PASSWORD", "").strip(),
            from_address=env.get("SMTP_FROM", "").strip(),
            to_address=env.get("SMTP_TO", "").strip(),
        )

        return cls(
            firebase_api_key=firebase_api_key,
            firebase_refresh_token=firebase_refresh_token,
            deskbird_api_base_url=env.get("DESKBIRD_API_BASE_URL", "https://api.deskbird.com").rstrip("/"),
            deskbird_subdomain=env.get("DESKBIRD_SUBDOMAIN", "").strip(),
            http_timeout_seconds=_get_int(env.get("DESKBIRD_HTTP_TIMEOUT_SECONDS"), 15),
            http_max_retries=_get_int(env.get("DESKBIRD_HTTP_MAX_RETRIES"), 3),
            dry_run=_get_bool(env.get("DRY_RUN"), True),
            smtp=smtp,
        )
