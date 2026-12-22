import pytest

from deskbird_automation.config import Config, ConfigError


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


def test_base_url_trailing_slash_is_stripped():
    config = Config.from_env(_base_env(DESKBIRD_API_BASE_URL="https://api.deskbird.com/"))
    assert config.deskbird_api_base_url == "https://api.deskbird.com"
