"""Local, file-based idempotency tracking.

Deskbird exposes no confirmed endpoint for listing a user's existing
bookings (see `deskbird_client` module docstring), so duplicate-booking
prevention across separate workflow runs (e.g. a re-triggered
`workflow_dispatch`) is handled entirely with our own bookkeeping: once a
rule has been successfully booked for a given reservation date, that fact is
recorded here. The GitHub Actions workflows commit this file back to the
repository after a successful run so the record survives between runs.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_STATE_PATH = Path("state/bookings.json")

# Keep the state file from growing forever; a desk booking is only ever
# relevant for a few weeks around its reservation date.
RETENTION_DAYS = 60


class StateStore:
    def __init__(self, path: Path = DEFAULT_STATE_PATH) -> None:
        self._path = path
        self._data: dict = self._load()

    def _load(self) -> dict:
        if not self._path.exists():
            return {"bookings": {}}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Could not read state file %s (%s); starting with empty state", self._path, exc)
            return {"bookings": {}}
        data.setdefault("bookings", {})
        return data

    @staticmethod
    def _key(rule_name: str, reservation_date: date) -> str:
        return f"{rule_name}:{reservation_date.isoformat()}"

    def is_already_booked(self, rule_name: str, reservation_date: date) -> bool:
        return self._key(rule_name, reservation_date) in self._data["bookings"]

    def mark_booked(
        self,
        rule_name: str,
        reservation_date: date,
        booking_id: Optional[str],
        booked_at_iso: str,
    ) -> None:
        self._data["bookings"][self._key(rule_name, reservation_date)] = {
            "rule_name": rule_name,
            "reservation_date": reservation_date.isoformat(),
            "booking_id": booking_id,
            "booked_at": booked_at_iso,
        }

    def prune_older_than(self, today: date, retention_days: int = RETENTION_DAYS) -> None:
        cutoff = today - timedelta(days=retention_days)
        self._data["bookings"] = {
            key: record
            for key, record in self._data["bookings"].items()
            if date.fromisoformat(record["reservation_date"]) >= cutoff
        }

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
