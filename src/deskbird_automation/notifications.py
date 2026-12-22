"""SMTP email notifications for booking outcomes.

SMTP is optional. When `SmtpConfig.configured` is False (no host/from/to
set), every notify_* method logs a warning and returns without raising, so a
missing SMTP configuration never blocks the booking logic itself.
"""

from __future__ import annotations

import html
import logging
import smtplib
from datetime import date
from email.message import EmailMessage

from .config import SmtpConfig
from .deskbird_client import BookingConfirmation
from .scheduler import BookingRule

logger = logging.getLogger(__name__)


class Notifier:
    def __init__(self, smtp_config: SmtpConfig) -> None:
        self._smtp_config = smtp_config

    def notify_success(
        self, rule: BookingRule, reservation_date: date, confirmation: BookingConfirmation
    ) -> None:
        self._send(
            subject=f"Deskbird: {rule.desk_name} geboekt voor {reservation_date.isoformat()}",
            text=(
                f"De boeking voor {rule.desk_name} (zoneItemId {rule.zone_item_id}) "
                f"op {reservation_date.isoformat()} is bevestigd door Deskbird.\n\n"
                f"Status: {confirmation.status}\n"
                f"Booking ID: {confirmation.booking_id or 'onbekend'}"
            ),
        )

    def notify_desk_unavailable(self, rule: BookingRule, reservation_date: date, detail: str) -> None:
        self._send(
            subject=f"Deskbird: {rule.desk_name} NIET beschikbaar op {reservation_date.isoformat()}",
            text=(
                f"{rule.desk_name} (zoneItemId {rule.zone_item_id}) kon niet geboekt worden "
                f"voor {reservation_date.isoformat()}.\n\n"
                "Er is bewust GEEN andere werkplek geprobeerd.\n\n"
                f"Details:\n{detail}"
            ),
        )

    def notify_authentication_failure(self, rule: BookingRule, reservation_date: date, detail: str) -> None:
        self._send(
            subject=f"Deskbird: authenticatie mislukt ({rule.desk_name}, {reservation_date.isoformat()})",
            text=(
                f"De Firebase-authenticatie is mislukt tijdens het boeken van {rule.desk_name} "
                f"voor {reservation_date.isoformat()}.\n\n"
                "Mogelijk is de refresh token verlopen of ingetrokken. Werk in dat geval de "
                "GitHub secret DESKBIRD_FIREBASE_REFRESH_TOKEN handmatig bij.\n\n"
                f"Details:\n{detail}"
            ),
        )

    def notify_api_failure(self, rule: BookingRule, reservation_date: date, detail: str) -> None:
        self._send(
            subject=f"Deskbird: API-storing bij boeken ({rule.desk_name}, {reservation_date.isoformat()})",
            text=(
                f"Het boeken van {rule.desk_name} voor {reservation_date.isoformat()} is mislukt "
                f"na meerdere pogingen door een API- of netwerkprobleem.\n\n"
                f"Details:\n{detail}"
            ),
        )

    def notify_unverifiable_booking(self, rule: BookingRule, reservation_date: date, detail: str) -> None:
        self._send(
            subject=f"Deskbird: boeking niet verifieerbaar ({rule.desk_name}, {reservation_date.isoformat()})",
            text=(
                f"Deskbird gaf geen eenduidige bevestiging voor {rule.desk_name} op "
                f"{reservation_date.isoformat()}. Controleer handmatig of de boeking bestaat.\n\n"
                f"Details:\n{detail}"
            ),
        )

    def notify_refresh_token_rotated(self) -> None:
        """Notify that Firebase issued a new refresh token on this run.

        The new token value is deliberately never included here (not even
        masked): it must never be sent by e-mail. Recovery is to re-run the
        local onboarding and update the GitHub secret from there.
        """
        self._send(
            subject="Deskbird: Firebase refresh token is vernieuwd",
            text=(
                "Bij het vernieuwen van het Firebase ID-token is een NIEUWE refresh token "
                "gedetecteerd die afwijkt van de huidige waarde in de GitHub secret "
                "DESKBIRD_FIREBASE_REFRESH_TOKEN. De nieuwe waarde wordt hier bewust niet "
                "meegestuurd.\n\n"
                "Werk de secret bij voordat de huidige token verloopt:\n"
                "1. Draai lokaal: python -m deskbird_automation.setup_auth\n"
                "2. Volg de instructies daar om de secret via GitHub CLI bij te werken, of "
                "handmatig via GitHub -> Settings -> Secrets and variables -> Actions.\n\n"
                "Zie README.md, sectie 'Token rotation', voor de volledige procedure."
            ),
        )

    def send_test_email(self) -> bool:
        """Send a standalone test e-mail; never touches Deskbird or bookings.

        Returns whether the e-mail was actually sent (False when SMTP is
        unconfigured, or the send itself failed) so a caller such as the CLI
        can report success/failure without duplicating SMTP logic.
        """
        return self._send(
            subject="Deskbird Automation - Test e-mail",
            text=(
                "Dit is een testmail van Deskbird Automation.\n\n"
                "De SMTP-configuratie is succesvol getest. Er is geen Deskbird-boeking "
                "of API-aanroep uitgevoerd om deze mail te versturen."
            ),
        )

    def _send(self, subject: str, text: str) -> bool:
        if not self._smtp_config.configured:
            logger.warning("SMTP is not configured; skipping notification: %s", subject)
            return False

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self._smtp_config.from_address
        message["To"] = self._smtp_config.to_address
        message.set_content(text)
        message.add_alternative(
            f"<html><body><pre>{html.escape(text)}</pre></body></html>", subtype="html"
        )

        try:
            with smtplib.SMTP(self._smtp_config.host, self._smtp_config.port, timeout=15) as server:
                if self._smtp_config.use_tls:
                    server.starttls()
                if self._smtp_config.username:
                    server.login(self._smtp_config.username, self._smtp_config.password)
                server.send_message(message)
            logger.info("Sent notification email: %s", subject)
            return True
        except smtplib.SMTPAuthenticationError:
            logger.error(
                "Failed to send notification email '%s': SMTP authentication failed. "
                "Check SMTP_USERNAME/SMTP_PASSWORD (for Gmail: use an App Password, "
                "not your account password).",
                subject,
            )
            return False
        except (smtplib.SMTPException, OSError):
            logger.error(
                "Failed to send notification email '%s': could not reach or use the SMTP "
                "server (host/port/TLS setting). Check SMTP_HOST, SMTP_PORT and SMTP_USE_TLS.",
                subject,
            )
            return False
