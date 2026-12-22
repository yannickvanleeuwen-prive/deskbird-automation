"""CLI entrypoint for the Deskbird booking automation.

Usage:
    python -m deskbird_automation.main --rule tuesday   # only the configured Tuesday rule(s)
    python -m deskbird_automation.main --rule all        # every rule in config.yaml (default)
    python -m deskbird_automation.main --test-email      # send a standalone SMTP test e-mail

Which desks, weekdays and times are booked comes entirely from `config.yaml`
(see `config.example.yaml`); this module has no desk IDs or schedule of its
own.

Exit code is 0 when every selected rule resulted in "booked", "dry_run",
"skipped_already_booked", "skipped_wrong_window" or
"skipped_outside_schedule_window"; 1 if any rule failed, the desk was
unavailable, or configuration itself was invalid (an email notification has
already been sent for booking-level failures; the non-zero exit code
additionally surfaces the problem in the GitHub Actions run itself).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import datetime, timezone
from typing import Mapping, Optional

from dotenv import load_dotenv

from .auth import FirebaseAuthClient
from .booking_service import BookingOutcome, BookingService
from .config import DEFAULT_CONFIG_PATH, WEEKDAY_NAMES, AppConfig, Config, ConfigError, SmtpConfig
from .deskbird_client import DeskbirdClient
from .notifications import Notifier
from .scheduler import BookingRule
from .state import DEFAULT_STATE_PATH, StateStore

logger = logging.getLogger(__name__)

OK_STATUSES = {
    "booked",
    "dry_run",
    "skipped_already_booked",
    "skipped_wrong_window",
    "skipped_outside_schedule_window",
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deskbird desk booking automation")
    parser.add_argument(
        "--rule",
        default="all",
        help=(
            "Which configured booking(s) to run: a weekday name from config.yaml "
            "(e.g. 'tuesday'), or 'all' for every configured booking (default: all)"
        ),
    )
    parser.add_argument(
        "--ignore-schedule-guard",
        action="store_true",
        help=(
            "Run even if the current local weekday/time does not match the rule's "
            "expected scheduled moment. The daily scheduled workflow relies on this "
            "guard so only the correctly-timed cron trigger proceeds; workflow_dispatch "
            "passes this flag to allow a manual run on any day or time."
        ),
    )
    parser.add_argument(
        "--test-email",
        action="store_true",
        help=(
            "Send a standalone test e-mail using the existing SMTP_* environment "
            "configuration, to SMTP_TO, then exit. Makes no Deskbird API calls or "
            "bookings, and does not read config.yaml."
        ),
    )
    return parser.parse_args(argv)


def run_test_email(env: Optional[Mapping[str, str]] = None) -> int:
    """Send a standalone SMTP test e-mail and return a process exit code.

    Deliberately independent of `Config.from_env`/`AppConfig.from_yaml`: a
    test-email run needs only SMTP settings, not Firebase credentials or
    config.yaml, so it works even before the rest of the app is configured.
    """
    smtp = SmtpConfig.from_env(env)
    if not smtp.configured:
        logger.error(
            "SMTP is not configured (SMTP_HOST, SMTP_FROM and SMTP_TO are all "
            "required); cannot send a test e-mail. See README.md, "
            "'E-mailnotificaties configureren'."
        )
        return 1

    notifier = Notifier(smtp_config=smtp)
    if notifier.send_test_email():
        logger.info("Test e-mail succesvol verzonden naar %s.", smtp.to_address)
        return 0

    logger.error("Versturen van de testmail is mislukt; zie de foutmelding hierboven.")
    return 1


def selected_rules(rule_arg: str, bookings: tuple[BookingRule, ...]) -> list[BookingRule]:
    if rule_arg == "all":
        return list(bookings)

    weekday = WEEKDAY_NAMES.get(rule_arg.strip().lower())
    if weekday is None:
        raise ConfigError(
            f"Unknown --rule value {rule_arg!r}; expected 'all' or one of: {', '.join(WEEKDAY_NAMES)}"
        )
    matching = [rule for rule in bookings if rule.weekday == weekday]
    if not matching:
        raise ConfigError(f"No booking configured for weekday {rule_arg!r} in config.yaml")
    return matching


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    load_dotenv()

    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.test_email:
        return run_test_email()

    try:
        app_config = AppConfig.from_yaml(DEFAULT_CONFIG_PATH)
        config = Config.from_env()
        rules = selected_rules(args.rule, app_config.bookings)
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    if app_config.notification_email:
        config = replace(config, smtp=replace(config.smtp, to_address=app_config.notification_email))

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
            "SMTP is not configured (SMTP_HOST/SMTP_FROM missing, or no notification "
            "e-mail in config.yaml); notifications will be logged only, not emailed."
        )
    if config.dry_run:
        logger.info("DRY_RUN=true: no real bookings will be created this run.")

    service = BookingService(
        config=config,
        auth_client=auth_client,
        deskbird_client=deskbird_client,
        state_store=state_store,
        notifier=notifier,
        tz=app_config.timezone,
        now=now,
        enforce_local_weekday=not args.ignore_schedule_guard,
        enforce_run_time_window=not args.ignore_schedule_guard,
    )

    outcomes: list[BookingOutcome] = []
    for rule in rules:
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
