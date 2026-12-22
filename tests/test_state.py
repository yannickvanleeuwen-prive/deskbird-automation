import json
from datetime import date

from deskbird_automation.state import StateStore


def test_missing_file_starts_empty(tmp_path):
    store = StateStore(path=tmp_path / "bookings.json")
    assert store.is_already_booked("Desk 4.07D", date(2026, 1, 13)) is False


def test_mark_booked_then_is_already_booked(tmp_path):
    store = StateStore(path=tmp_path / "bookings.json")
    store.mark_booked("Desk 4.07D", date(2026, 1, 13), booking_id="abc", booked_at_iso="2026-01-06T00:01:00+00:00")

    assert store.is_already_booked("Desk 4.07D", date(2026, 1, 13)) is True
    assert store.is_already_booked("Desk 4.14D", date(2026, 1, 13)) is False
    assert store.is_already_booked("Desk 4.07D", date(2026, 1, 20)) is False


def test_save_and_reload_round_trip(tmp_path):
    path = tmp_path / "bookings.json"
    store = StateStore(path=path)
    store.mark_booked("Desk 4.07D", date(2026, 1, 13), booking_id="abc", booked_at_iso="2026-01-06T00:01:00+00:00")
    store.save()

    assert path.exists()
    reloaded = StateStore(path=path)
    assert reloaded.is_already_booked("Desk 4.07D", date(2026, 1, 13)) is True


def test_corrupt_state_file_starts_fresh_instead_of_raising(tmp_path):
    path = tmp_path / "bookings.json"
    path.write_text("not valid json", encoding="utf-8")

    store = StateStore(path=path)

    assert store.is_already_booked("Desk 4.07D", date(2026, 1, 13)) is False


def test_prune_older_than_removes_old_entries_only(tmp_path):
    store = StateStore(path=tmp_path / "bookings.json")
    store.mark_booked("Desk 4.07D", date(2026, 1, 1), booking_id="old", booked_at_iso="2026-01-01T00:00:00+00:00")
    store.mark_booked("Desk 4.07D", date(2026, 3, 1), booking_id="new", booked_at_iso="2026-03-01T00:00:00+00:00")

    store.prune_older_than(today=date(2026, 3, 1), retention_days=30)

    assert store.is_already_booked("Desk 4.07D", date(2026, 1, 1)) is False
    assert store.is_already_booked("Desk 4.07D", date(2026, 3, 1)) is True
