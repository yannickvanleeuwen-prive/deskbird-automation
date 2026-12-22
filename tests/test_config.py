from datetime import time
from zoneinfo import ZoneInfo

import pytest

from deskbird_automation.config import AppConfig, Config, ConfigError


def _base_env(**overrides):
    env = {
        "FIREBASE_API_KEY": "fake-api-key",
        "DESKBIRD_FIREBASE_REFRESH_TOKEN": "fake-refresh-token",
    }
    env.update(overrides)
    return env


def test_from_env_requires_firebase_api_key():
    env = _base_env()
    del env["FIREBASE_API_KEY"]
    with pytest.raises(ConfigError, match="FIREBASE_API_KEY"):
        Config.from_env(env)


def test_from_env_requires_refresh_token():
    env = _base_env()
    del env["DESKBIRD_FIREBASE_REFRESH_TOKEN"]
    with pytest.raises(ConfigError, match="DESKBIRD_FIREBASE_REFRESH_TOKEN"):
        Config.from_env(env)


def test_from_env_defaults():
    config = Config.from_env(_base_env())
    assert config.deskbird_api_base_url == "https://api.deskbird.com"
    assert config.http_timeout_seconds == 15
    assert config.http_max_retries == 3
    assert config.dry_run is True
    assert config.smtp.configured is False


def test_dry_run_can_be_disabled():
    config = Config.from_env(_base_env(DRY_RUN="false"))
    assert config.dry_run is False


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on"])
def test_dry_run_truthy_values(value):
    config = Config.from_env(_base_env(DRY_RUN=value))
    assert config.dry_run is True


def test_smtp_configured_requires_host_from_and_to():
    env = _base_env(
        SMTP_HOST="smtp.example.com",
        SMTP_FROM="bot@example.com",
        SMTP_TO="me@example.com",
    )
    config = Config.from_env(env)
    assert config.smtp.configured is True
    assert config.smtp.port == 587


def test_smtp_use_tls_defaults_to_true():
    config = Config.from_env(_base_env())
    assert config.smtp.use_tls is True


def test_smtp_use_tls_can_be_disabled():
    config = Config.from_env(_base_env(SMTP_USE_TLS="false"))
    assert config.smtp.use_tls is False


def test_gmail_style_smtp_env_is_parsed_correctly():
    env = _base_env(
        SMTP_HOST="smtp.gmail.com",
        SMTP_PORT="587",
        SMTP_USERNAME="me@gmail.com",
        SMTP_PASSWORD="an-app-password",
        SMTP_FROM="me@gmail.com",
        SMTP_TO="me@gmail.com",
        SMTP_USE_TLS="true",
    )
    config = Config.from_env(env)
    assert config.smtp.configured is True
    assert config.smtp.host == "smtp.gmail.com"
    assert config.smtp.port == 587
    assert config.smtp.use_tls is True


def test_base_url_trailing_slash_is_stripped():
    config = Config.from_env(_base_env(DESKBIRD_API_BASE_URL="https://api.deskbird.com/"))
    assert config.deskbird_api_base_url == "https://api.deskbird.com"


# --- AppConfig.from_yaml (config.yaml) -----------------------------------------------


def _write_yaml(tmp_path, content: str, name: str = "config.yaml"):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_app_config_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        AppConfig.from_yaml(tmp_path / "does-not-exist.yaml")


def test_app_config_invalid_yaml_raises(tmp_path):
    path = _write_yaml(tmp_path, "bookings: [this is not: valid: yaml")
    with pytest.raises(ConfigError, match="YAML"):
        AppConfig.from_yaml(path)


def test_app_config_top_level_must_be_mapping(tmp_path):
    path = _write_yaml(tmp_path, "- just\n- a\n- list\n")
    with pytest.raises(ConfigError, match="mapping"):
        AppConfig.from_yaml(path)


def test_app_config_requires_bookings_key(tmp_path):
    path = _write_yaml(tmp_path, "timezone: Europe/Amsterdam\n")
    with pytest.raises(ConfigError, match="bookings"):
        AppConfig.from_yaml(path)


def test_app_config_rejects_empty_bookings_list(tmp_path):
    path = _write_yaml(tmp_path, "bookings: []\n")
    with pytest.raises(ConfigError, match="bookings"):
        AppConfig.from_yaml(path)


def test_app_config_valid_minimal_bookings(tmp_path):
    path = _write_yaml(
        tmp_path,
        """
bookings:
  - weekday: tuesday
    zone_item_id: 111
""",
    )
    config = AppConfig.from_yaml(path)

    assert config.timezone == ZoneInfo("Europe/Amsterdam")  # default
    assert len(config.bookings) == 1
    rule = config.bookings[0]
    assert rule.weekday == 1
    assert rule.zone_item_id == 111
    assert rule.start_time == time(7, 0)  # default
    assert rule.end_time == time(19, 0)  # default
    assert "111" in rule.desk_name  # generated label, no personal default name
    assert config.notification_email is None


def test_app_config_multiple_weekdays_desks_and_times(tmp_path):
    path = _write_yaml(
        tmp_path,
        """
timezone: Europe/Berlin
notifications:
  email: colleague@example.com
bookings:
  - weekday: monday
    zone_item_id: 1
    start_time: "08:00"
    end_time: "16:00"
    label: "Monday desk"
  - weekday: wednesday
    zone_item_id: 2
    start_time: "09:00"
    end_time: "17:30"
    label: "Wednesday desk"
""",
    )
    config = AppConfig.from_yaml(path)

    assert config.timezone == ZoneInfo("Europe/Berlin")
    assert config.notification_email == "colleague@example.com"
    assert [r.weekday for r in config.bookings] == [0, 2]
    assert config.bookings[0].desk_name == "Monday desk"
    assert config.bookings[0].start_time == time(8, 0)
    assert config.bookings[1].end_time == time(17, 30)


def test_app_config_invalid_weekday_raises(tmp_path):
    path = _write_yaml(tmp_path, "bookings:\n  - weekday: someday\n    zone_item_id: 1\n")
    with pytest.raises(ConfigError, match="weekday"):
        AppConfig.from_yaml(path)


def test_app_config_invalid_time_format_raises(tmp_path):
    path = _write_yaml(
        tmp_path, "bookings:\n  - weekday: tuesday\n    zone_item_id: 1\n    start_time: '7am'\n"
    )
    with pytest.raises(ConfigError, match="start_time"):
        AppConfig.from_yaml(path)


def test_app_config_invalid_zone_item_id_raises(tmp_path):
    path = _write_yaml(tmp_path, "bookings:\n  - weekday: tuesday\n    zone_item_id: 'not-a-number'\n")
    with pytest.raises(ConfigError, match="zone_item_id"):
        AppConfig.from_yaml(path)


def test_app_config_missing_required_field_raises(tmp_path):
    path = _write_yaml(tmp_path, "bookings:\n  - weekday: tuesday\n")
    with pytest.raises(ConfigError, match="missing required field"):
        AppConfig.from_yaml(path)


def test_app_config_invalid_timezone_raises(tmp_path):
    path = _write_yaml(
        tmp_path, "timezone: Not/A_Real_Zone\nbookings:\n  - weekday: tuesday\n    zone_item_id: 1\n"
    )
    with pytest.raises(ConfigError, match="timezone"):
        AppConfig.from_yaml(path)


def test_app_config_invalid_notifications_email_type_raises(tmp_path):
    path = _write_yaml(
        tmp_path,
        "notifications:\n  email: 12345\nbookings:\n  - weekday: tuesday\n    zone_item_id: 1\n",
    )
    with pytest.raises(ConfigError, match="notifications.email"):
        AppConfig.from_yaml(path)


def test_app_config_never_falls_back_to_a_default_desk(tmp_path):
    """No code path should ever substitute the original project's real desk
    IDs (1090573 / 1090577) when config.yaml is missing or invalid."""
    with pytest.raises(ConfigError):
        AppConfig.from_yaml(tmp_path / "config.yaml")


def test_smtp_config_from_env_standalone_does_not_require_firebase():
    from deskbird_automation.config import SmtpConfig

    env = {
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_FROM": "me@gmail.com",
        "SMTP_TO": "me@gmail.com",
    }
    smtp = SmtpConfig.from_env(env)
    assert smtp.configured is True
    assert smtp.host == "smtp.gmail.com"


def test_smtp_config_from_env_defaults_when_empty():
    from deskbird_automation.config import SmtpConfig

    smtp = SmtpConfig.from_env({})
    assert smtp.configured is False
    assert smtp.port == 587
    assert smtp.use_tls is True
