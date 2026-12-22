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


# --- fork isolation: state is keyed only by (desk label, date), nothing else --------


def test_state_file_contains_no_auth_or_identity_data(tmp_path):
    """The state file is committed to each fork's own repo, so it must never
    carry anything beyond the (desk label, date, booking id) it needs for
    dedup -- no token, no user id, no account identifier of any kind."""
    path = tmp_path / "bookings.json"
    store = StateStore(path=path)
    store.mark_booked("My desk", date(2026, 1, 13), booking_id="booking-1", booked_at_iso="2026-01-06T00:01:00+00:00")
    store.save()

    raw = path.read_text(encoding="utf-8")
    record = json.loads(raw)["bookings"]["My desk:2026-01-13"]
    assert set(record.keys()) == {"rule_name", "reservation_date", "booking_id", "booked_at"}


def test_different_desk_labels_never_share_a_dedup_key(tmp_path):
    """Two differently-configured forks (or two rules in the same fork) never
    collide on the same state key, even for the same date."""
    store = StateStore(path=tmp_path / "bookings.json")
    store.mark_booked("Colleague A's desk", date(2026, 1, 13), booking_id="a", booked_at_iso="2026-01-06T00:01:00+00:00")

    assert store.is_already_booked("Colleague A's desk", date(2026, 1, 13)) is True
    assert store.is_already_booked("Colleague B's desk", date(2026, 1, 13)) is False
