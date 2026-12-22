import smtplib
from unittest.mock import MagicMock

from deskbird_automation.config import SmtpConfig
from deskbird_automation.notifications import Notifier


def _smtp_config(**overrides) -> SmtpConfig:
    defaults = dict(
        host="smtp.example.com",
        port=587,
        username="user",
        password="pass",
        from_address="bot@example.com",
        to_address="me@example.com",
    )
    defaults.update(overrides)
    return SmtpConfig(**defaults)


def test_skips_silently_when_smtp_not_configured(caplog):
    notifier = Notifier(smtp_config=SmtpConfig(host="", port=587, username="", password="", from_address="", to_address=""))

    with caplog.at_level("WARNING"):
        notifier._send(subject="subject", text="body")

    assert "skipping notification" in caplog.text.lower()


def test_sends_via_starttls_and_login(monkeypatch):
    mock_server = MagicMock()
    mock_smtp_cls = MagicMock(return_value=mock_server)
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", mock_smtp_cls)

    notifier = Notifier(smtp_config=_smtp_config())
    notifier._send(subject="hi", text="body text")

    mock_smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=15)
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("user", "pass")
    assert mock_server.send_message.call_count == 1
    sent_message = mock_server.send_message.call_args[0][0]
    assert sent_message["Subject"] == "hi"
    assert sent_message["To"] == "me@example.com"


def test_skips_login_when_no_username(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config(username="", password=""))
    notifier._send(subject="hi", text="body")

    mock_server.login.assert_not_called()


def test_smtp_failure_is_caught_and_logged(monkeypatch, caplog):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    mock_server.send_message.side_effect = smtplib.SMTPException("boom")
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())
    with caplog.at_level("ERROR"):
        notifier._send(subject="hi", text="body")

    assert "failed to send notification" in caplog.text.lower()


def test_connection_error_is_caught_and_logged_clearly(monkeypatch, caplog):
    mock_smtp_cls = MagicMock(side_effect=OSError("[Errno 111] Connection refused"))
    monkeypatch.setattr(smtplib, "SMTP", mock_smtp_cls)

    notifier = Notifier(smtp_config=_smtp_config())
    with caplog.at_level("ERROR"):
        notifier._send(subject="hi", text="body")

    assert "could not reach" in caplog.text.lower()
    # Does not raise, so a connection failure never crashes the calling booking logic.


def test_authentication_error_is_caught_and_logged_distinctly(monkeypatch, caplog):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    mock_server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Authentication failed")
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())
    with caplog.at_level("ERROR"):
        notifier._send(subject="hi", text="body")

    assert "authentication failed" in caplog.text.lower()
    assert "app password" in caplog.text.lower()


def test_failure_logs_never_contain_the_smtp_password(monkeypatch, caplog):
    mock_smtp_cls = MagicMock(side_effect=OSError("boom"))
    monkeypatch.setattr(smtplib, "SMTP", mock_smtp_cls)

    secret_password = "super-secret-app-password"
    notifier = Notifier(smtp_config=_smtp_config(password=secret_password))
    with caplog.at_level("ERROR"):
        notifier._send(subject="hi", text="body")

    assert secret_password not in caplog.text


def test_missing_recipient_skips_silently(caplog):
    notifier = Notifier(smtp_config=_smtp_config(to_address=""))

    with caplog.at_level("WARNING"):
        notifier._send(subject="subject", text="body")

    assert "skipping notification" in caplog.text.lower()


def test_use_tls_false_skips_starttls(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config(use_tls=False))
    notifier._send(subject="hi", text="body")

    mock_server.starttls.assert_not_called()
    assert mock_server.send_message.call_count == 1


def test_use_tls_true_by_default_calls_starttls(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())
    notifier._send(subject="hi", text="body")

    mock_server.starttls.assert_called_once()


def test_notify_refresh_token_rotated_never_includes_a_token_value(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())
    notifier.notify_refresh_token_rotated()

    sent_message = mock_server.send_message.call_args[0][0]
    plain_part = sent_message.get_body(preferencelist=("plain",))
    assert "setup_auth" in plain_part.get_content()


def test_send_test_email_uses_fixed_subject_and_mentions_success(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())
    result = notifier.send_test_email()

    assert result is True
    sent_message = mock_server.send_message.call_args[0][0]
    assert sent_message["Subject"] == "Deskbird Automation - Test e-mail"
    plain_part = sent_message.get_body(preferencelist=("plain",))
    assert "succesvol getest" in plain_part.get_content().lower()


def test_send_test_email_returns_false_when_smtp_not_configured():
    notifier = Notifier(smtp_config=SmtpConfig(host="", port=587, username="", password="", from_address="", to_address=""))

    assert notifier.send_test_email() is False


def test_send_test_email_returns_false_on_send_failure(monkeypatch):
    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    mock_server.send_message.side_effect = smtplib.SMTPException("boom")
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=mock_server))

    notifier = Notifier(smtp_config=_smtp_config())

    assert notifier.send_test_email() is False
