"""Configuration for the Deskbird automation.

Two separate sources, kept deliberately apart:

- `Config` (this module, `from_env`): secrets and infrastructure settings
  (Firebase/Deskbird credentials, SMTP credentials, HTTP tuning, dry-run) --
  these come from the environment (GitHub Secrets in CI, `.env` locally).
- `AppConfig` (this module, `from_yaml`): which desks to book, on which
  weekdays, at what times, in which timezone, and where to send
  notifications -- these come from `config.yaml`, which every fork edits for
  itself and never commits (see `config.example.yaml`).

Nothing in this module falls back to any one person's desks, timezone, or
e-mail address; missing or invalid configuration always raises `ConfigError`
rather than silently booking the wrong desk.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
from typing import Mapping, Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from .scheduler import BookingRule

DEFAULT_CONFIG_PATH = Path("config.yaml")
DEFAULT_TIMEZONE_NAME = "Europe/Amsterdam"
DEFAULT_BOOKING_START_TIME = "07:00"
DEFAULT_BOOKING_END_TIME = "19:00"

WEEKDAY_NAMES: dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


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
    use_tls: bool = True

    @property
    def configured(self) -> bool:
        """True when enough SMTP settings are present to attempt sending mail."""
        return bool(self.host and self.from_address and self.to_address)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "SmtpConfig":
        """Build SMTP settings from the environment alone.

        Unlike `Config.from_env`, this never requires Firebase/Deskbird
        settings -- used by `--test-email`, which only needs to reach an SMTP
        server, not Deskbird.
        """
        env = env if env is not None else os.environ
        return cls(
            host=env.get("SMTP_HOST", "").strip(),
            port=_get_int(env.get("SMTP_PORT"), 587),
            username=env.get("SMTP_USERNAME", "").strip(),
            password=env.get("SMTP_PASSWORD", "").strip(),
            from_address=env.get("SMTP_FROM", "").strip(),
            to_address=env.get("SMTP_TO", "").strip(),
            use_tls=_get_bool(env.get("SMTP_USE_TLS"), True),
        )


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

        smtp = SmtpConfig.from_env(env)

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


# --- config.yaml: bookings, timezone, notification recipient -----------------------


def _parse_weekday(value: object, index: int) -> int:
    if isinstance(value, str) and value.strip().lower() in WEEKDAY_NAMES:
        return WEEKDAY_NAMES[value.strip().lower()]
    raise ConfigError(
        f"bookings[{index}].weekday has invalid value {value!r}; "
        f"expected one of: {', '.join(WEEKDAY_NAMES)}"
    )


def _parse_time_of_day(value: object, index: int, field_name: str) -> time:
    if isinstance(value, str):
        try:
            return datetime.strptime(value.strip(), "%H:%M").time()
        except ValueError:
            pass
    raise ConfigError(f"bookings[{index}].{field_name} has invalid value {value!r}; expected 'HH:MM'")


def _parse_zone_item_id(value: object, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"bookings[{index}].zone_item_id has invalid value {value!r}; expected an integer")
    return value


def _parse_booking_rule(raw: object, index: int) -> BookingRule:
    if not isinstance(raw, dict):
        raise ConfigError(f"bookings[{index}] must be a mapping")

    missing = [field for field in ("weekday", "zone_item_id") if field not in raw]
    if missing:
        raise ConfigError(f"bookings[{index}] is missing required field(s): {missing}")

    weekday = _parse_weekday(raw["weekday"], index)
    zone_item_id = _parse_zone_item_id(raw["zone_item_id"], index)
    start_time = _parse_time_of_day(raw.get("start_time", DEFAULT_BOOKING_START_TIME), index, "start_time")
    end_time = _parse_time_of_day(raw.get("end_time", DEFAULT_BOOKING_END_TIME), index, "end_time")

    label = raw.get("label")
    if not label:
        label = f"desk (zoneItemId {zone_item_id})"
    if not isinstance(label, str):
        raise ConfigError(f"bookings[{index}].label must be a string")

    return BookingRule(
        weekday=weekday,
        desk_name=label,
        zone_item_id=zone_item_id,
        start_time=start_time,
        end_time=end_time,
    )


@dataclass(frozen=True)
class AppConfig:
    timezone: ZoneInfo
    bookings: tuple[BookingRule, ...]
    notification_email: Optional[str]

    @classmethod
    def from_yaml(cls, path: Union[str, Path] = DEFAULT_CONFIG_PATH) -> "AppConfig":
        path = Path(path)
        if not path.exists():
            raise ConfigError(
                f"Configuration file not found at '{path}'. Copy config.example.yaml to "
                f"'{path.name}' in the repository root and fill in your own settings."
            )

        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ConfigError(f"Could not parse '{path}' as YAML: {exc}") from exc

        if not isinstance(raw, dict):
            raise ConfigError(f"'{path}' must contain a YAML mapping at the top level")

        timezone_name = raw.get("timezone", DEFAULT_TIMEZONE_NAME)
        try:
            tz = ZoneInfo(str(timezone_name))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ConfigError(f"'{path}' has an invalid 'timezone' value {timezone_name!r}: {exc}") from exc

        raw_bookings = raw.get("bookings")
        if not isinstance(raw_bookings, list) or not raw_bookings:
            raise ConfigError(
                f"'{path}' must define a non-empty 'bookings' list (see config.example.yaml)"
            )
        bookings = tuple(_parse_booking_rule(entry, i) for i, entry in enumerate(raw_bookings))

        notifications = raw.get("notifications") or {}
        if not isinstance(notifications, dict):
            raise ConfigError(f"'notifications' in '{path}' must be a mapping")
        notification_email = notifications.get("email")
        if notification_email is not None and not isinstance(notification_email, str):
            raise ConfigError(f"'notifications.email' in '{path}' must be a string")

        return cls(timezone=tz, bookings=bookings, notification_email=notification_email or None)
