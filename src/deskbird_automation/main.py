"""CLI entrypoint for the Deskbird booking automation.

Usage:
    python -m deskbird_automation.main --rule tuesday
    python -m deskbird_automation.main --rule friday
    python -m deskbird_automation.main --rule all        # workflow_dispatch

Exit code is 0 when every selected rule resulted in "booked", "dry_run" or
"skipped_already_booked"; 1 if any rule failed or the desk was unavailable
(an email notification has already been sent in both of those cases; the
non-zero exit code additionally surfaces the problem in the GitHub Actions
run itself).
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

from .auth import FirebaseAuthClient
from .booking_service import BookingOutcome, BookingService
from .config import Config, ConfigError
from .deskbird_client import DeskbirdClient
from .notifications import Notifier
from .scheduler import BOOKING_RULES
from .state import DEFAULT_STATE_PATH, StateStore

logger = logging.getLogger(__name__)

RULES_BY_NAME = {
    "tuesday": BOOKING_RULES[0],
    "friday": BOOKING_RULES[1],
}

OK_STATUSES = {"booked", "dry_run", "skipped_already_booked", "skipped_wrong_window"}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deskbird desk booking automation")
    parser.add_argument(
        "--rule",
        choices=["tuesday", "friday", "all"],
        default="all",
        help="Which booking rule(s) to run (default: all)",
    )
    parser.add_argument(
        "--ignore-weekday-guard",
        action="store_true",
        help=(
            "Run even if the current Europe/Amsterdam weekday does not match the rule. "
            "The scheduled workflows rely on this guard to avoid a duplicate run from the "
            "two DST-covering cron triggers; manual workflow_dispatch runs disable it."
        ),
    )
    return parser.parse_args(argv)


def selected_rules(rule_arg: str):
    if rule_arg == "all":
        return list(BOOKING_RULES)
    return [RULES_BY_NAME[rule_arg]]


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    load_dotenv()

    args = parse_args(sys.argv[1:] if argv is None else argv)

    try:
        config = Config.from_env()
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    now = datetime.now(timezone.utc)
    auth_client = FirebaseAuthClient(
        api_key=config.firebase_api_key,
        refresh_token=config.firebase_refresh_token,
        timeout_seconds=config.http_timeout_seconds,
    )
    deskbird_client = DeskbirdClient(
        base_url=config.deskbird_api_base_url,
        timeout_seconds=config.http_timeout_seconds,
    )
    state_store = StateStore(path=DEFAULT_STATE_PATH)
    notifier = Notifier(smtp_config=config.smtp)

    if not config.smtp.configured:
        logger.warning(
            "SMTP is not configured (SMTP_HOST/SMTP_FROM/SMTP_TO missing); "
            "notifications will be logged only, not emailed."
        )
    if config.dry_run:
        logger.info("DRY_RUN=true: no real bookings will be created this run.")

    service = BookingService(
        config=config,
        auth_client=auth_client,
        deskbird_client=deskbird_client,
        state_store=state_store,
        notifier=notifier,
        now=now,
        enforce_local_weekday=not args.ignore_weekday_guard,
    )

    outcomes: list[BookingOutcome] = []
    for rule in selected_rules(args.rule):
        outcome = service.run(rule)
        outcomes.append(outcome)
        logger.info(
            "Result for %s on %s: %s (%s)",
            rule.desk_name,
            outcome.reservation_date,
            outcome.status,
            outcome.detail,
        )

    state_store.prune_older_than(today=now.date())
    state_store.save()

    if any(outcome.status not in OK_STATUSES for outcome in outcomes):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
