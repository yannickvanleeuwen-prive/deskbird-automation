import json
import smtplib
from unittest.mock import MagicMock

import pytest
import responses

from deskbird_automation import main as main_module
from deskbird_automation.auth import FIREBASE_REFRESH_URL
from deskbird_automation.config import ConfigError
from deskbird_automation.scheduler import BookingRule
from datetime import time

TUESDAY_ZONE_ITEM_ID = 1090573
FRIDAY_ZONE_ITEM_ID = 1090577

BOOKINGS = (
    BookingRule(weekday=1, desk_name="Desk A", zone_item_id=TUESDAY_ZONE_ITEM_ID, start_time=time(7, 0), end_time=time(19, 0)),
    BookingRule(weekday=4, desk_name="Desk B", zone_item_id=FRIDAY_ZONE_ITEM_ID, start_time=time(7, 0), end_time=time(19, 0)),
)

CONFIG_YAML = """
timezone: Europe/Amsterdam
bookings:
  - weekday: tuesday
    zone_item_id: 1090573
    start_time: "07:00"
    end_time: "19:00"
  - weekday: friday
    zone_item_id: 1090577
    start_time: "07:00"
    end_time: "19:00"
"""


def _write_config(tmp_path, content=CONFIG_YAML):
    (tmp_path / "config.yaml").write_text(content, encoding="utf-8")


def test_parse_args_default_is_all():
    args = main_module.parse_args([])
    assert args.rule == "all"


def test_selected_rules_all_returns_every_booking():
    assert main_module.selected_rules("all", BOOKINGS) == list(BOOKINGS)


def test_selected_rules_matches_by_weekday_name():
    assert main_module.selected_rules("tuesday", BOOKINGS) == [BOOKINGS[0]]
    assert main_module.selected_rules("Friday", BOOKINGS) == [BOOKINGS[1]]


def test_selected_rules_rejects_unknown_weekday_name():
    with pytest.raises(ConfigError, match="Unknown --rule value"):
        main_module.selected_rules("someday", BOOKINGS)


def test_selected_rules_rejects_weekday_not_in_config():
    with pytest.raises(ConfigError, match="No booking configured"):
        main_module.selected_rules("monday", BOOKINGS)


def _set_base_env(monkeypatch, **overrides):
    env = {
        "FIREBASE_API_KEY": "api-key",
        "DESKBIRD_FIREBASE_REFRESH_TOKEN": "refresh-token",
        "DRY_RUN": "true",
    }
    env.update(overrides)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_main_returns_1_when_config_yaml_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _set_base_env(monkeypatch)

    exit_code = main_module.main(["--rule", "tuesday"])

    assert exit_code == 1


def test_main_returns_1_when_required_secrets_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_config(tmp_path)
    monkeypatch.delenv("FIREBASE_API_KEY", raising=False)
    monkeypatch.delenv("DESKBIRD_FIREBASE_REFRESH_TOKEN", raising=False)

    exit_code = main_module.main(["--rule", "tuesday"])

    assert exit_code == 1


def test_main_returns_1_for_rule_not_in_config(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_config(tmp_path)
    _set_base_env(monkeypatch)

    exit_code = main_module.main(["--rule", "monday"])

    assert exit_code == 1


def test_main_dry_run_end_to_end(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_config(tmp_path)
    _set_base_env(monkeypatch, DRY_RUN="true")

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-schedule-guard"])

    assert exit_code == 0
    assert not (tmp_path / "state" / "bookings.json").exists() or json.loads(
        (tmp_path / "state" / "bookings.json").read_text()
    )["bookings"] == {}


@responses.activate
def test_main_real_booking_end_to_end_marks_state(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_config(tmp_path)
    _set_base_env(monkeypatch, DRY_RUN="false")

    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={
            "id_token": "id-token-1",
            "refresh_token": "refresh-token",
            "user_id": "user-1",
            "expires_in": "3600",
        },
        status=200,
    )
    responses.add(
        responses.POST,
        "https://api.deskbird.com/v1.2/bookings",
        json={
            "successfulBookings": [
                {"zoneItemId": TUESDAY_ZONE_ITEM_ID, "status": "accepted", "id": "booking-1"}
            ]
        },
        status=200,
    )

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-schedule-guard"])

    assert exit_code == 0
    state = json.loads((tmp_path / "state" / "bookings.json").read_text())
    assert len(state["bookings"]) == 1


@responses.activate
def test_main_desk_unavailable_returns_1(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_config(tmp_path)
    _set_base_env(monkeypatch, DRY_RUN="false")

    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={
            "id_token": "id-token-1",
            "refresh_token": "refresh-token",
            "user_id": "user-1",
            "expires_in": "3600",
        },
        status=200,
    )
    responses.add(
        responses.POST,
        "https://api.deskbird.com/v1.2/bookings",
        json={"successfulBookings": []},
        status=200,
    )

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-schedule-guard"])

    assert exit_code == 1


def test_main_uses_notification_email_from_config_yaml(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config_with_email = CONFIG_YAML + "\nnotifications:\n  email: colleague@example.com\n"
    _write_config(tmp_path, config_with_email)
    _set_base_env(
        monkeypatch,
        DRY_RUN="true",
        SMTP_HOST="smtp.example.com",
        SMTP_FROM="bot@example.com",
        SMTP_TO="env-default@example.com",
    )

    captured = {}
    original_init = main_module.Notifier.__init__

    def capture_init(self, smtp_config):
        captured["to_address"] = smtp_config.to_address
        original_init(self, smtp_config)

    monkeypatch.setattr(main_module.Notifier, "__init__", capture_init)

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-schedule-guard"])

    assert exit_code == 0
    assert captured["to_address"] == "colleague@example.com"


def test_test_email_returns_1_when_smtp_not_configured(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in ("SMTP_HOST", "SMTP_FROM", "SMTP_TO", "FIREBASE_API_KEY", "DESKBIRD_FIREBASE_REFRESH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    exit_code = main_module.main(["--test-email"])

    assert exit_code == 1


@responses.activate
def test_test_email_succeeds_without_firebase_or_config_yaml(monkeypatch, tmp_path):
    # No config.yaml, no FIREBASE_* secrets: --test-email must not need either.
    monkeypatch.chdir(tmp_path)
    for key in ("FIREBASE_API_KEY", "DESKBIRD_FIREBASE_REFRESH_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "bot@example.com")
    monkeypatch.setenv("SMTP_TO", "me@example.com")

    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    # `responses` with no registered mocks: any Deskbird/Firebase HTTP call
    # made via `requests` would raise ConnectionError here, proving none happened.
    exit_code = main_module.main(["--test-email"])

    assert exit_code == 0
    sent_message = mock_server.send_message.call_args[0][0]
    assert sent_message["Subject"] == "Deskbird Automation - Test e-mail"
    assert sent_message["To"] == "me@example.com"


def test_test_email_returns_1_when_send_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "bot@example.com")
    monkeypatch.setenv("SMTP_TO", "me@example.com")

    monkeypatch.setattr(smtplib, "SMTP", MagicMock(side_effect=OSError("connection refused")))

    exit_code = main_module.main(["--test-email"])

    assert exit_code == 1
