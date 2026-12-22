import json

import pytest
import responses

from deskbird_automation import main as main_module
from deskbird_automation.auth import FIREBASE_REFRESH_URL
from deskbird_automation.scheduler import BOOKING_RULES


def test_parse_args_default_is_all():
    args = main_module.parse_args([])
    assert args.rule == "all"


def test_parse_args_rejects_unknown_rule():
    with pytest.raises(SystemExit):
        main_module.parse_args(["--rule", "wednesday"])


def test_selected_rules_all_returns_both():
    assert main_module.selected_rules("all") == list(BOOKING_RULES)


def test_selected_rules_tuesday_only():
    assert main_module.selected_rules("tuesday") == [BOOKING_RULES[0]]


def _set_base_env(monkeypatch, **overrides):
    env = {
        "FIREBASE_API_KEY": "api-key",
        "DESKBIRD_FIREBASE_REFRESH_TOKEN": "refresh-token",
        "DRY_RUN": "true",
    }
    env.update(overrides)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_main_returns_1_when_required_config_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FIREBASE_API_KEY", raising=False)
    monkeypatch.delenv("DESKBIRD_FIREBASE_REFRESH_TOKEN", raising=False)

    exit_code = main_module.main(["--rule", "tuesday"])

    assert exit_code == 1


def test_main_dry_run_end_to_end(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _set_base_env(monkeypatch, DRY_RUN="true")

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-weekday-guard"])

    assert exit_code == 0
    assert not (tmp_path / "state" / "bookings.json").exists() or json.loads(
        (tmp_path / "state" / "bookings.json").read_text()
    )["bookings"] == {}


@responses.activate
def test_main_real_booking_end_to_end_marks_state(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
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
                {"zoneItemId": BOOKING_RULES[0].zone_item_id, "status": "accepted", "id": "booking-1"}
            ]
        },
        status=200,
    )

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-weekday-guard"])

    assert exit_code == 0
    state = json.loads((tmp_path / "state" / "bookings.json").read_text())
    assert len(state["bookings"]) == 1


@responses.activate
def test_main_desk_unavailable_returns_1(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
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

    exit_code = main_module.main(["--rule", "tuesday", "--ignore-weekday-guard"])

    assert exit_code == 1
