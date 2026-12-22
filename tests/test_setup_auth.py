import base64
import json
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import responses

from deskbird_automation import setup_auth
from deskbird_automation.auth import FIREBASE_REFRESH_URL

# --- Fakes for the Playwright sync API, so tests never import real playwright -----


class FakeTimeoutError(Exception):
    pass


class FakeResponse:
    def __init__(self, url, json_body=None, method="POST", status=200, bad_json=False):
        self.url = url
        self.status = status
        self._json_body = json_body
        self._bad_json = bad_json
        self.request = SimpleNamespace(method=method)

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._json_body


class FakeExpectResponseContext:
    """Mimics Playwright's expect_response: applies the real predicate to a
    sequence of candidate responses (as if they arrived over time) and
    resolves to the first match, or raises a timeout-like error if none
    match — same semantics real Playwright uses."""

    def __init__(self, candidates, predicate):
        self._candidates = candidates
        self._predicate = predicate
        self._value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        for candidate in self._candidates:
            if self._predicate(candidate):
                self._value = candidate
                return False
        raise FakeTimeoutError("no matching response observed")

    @property
    def value(self):
        return self._value


class FakePage:
    def __init__(self, candidates):
        self._candidates = list(candidates)
        self.goto_called_with = None

    def goto(self, url):
        self.goto_called_with = url

    def expect_response(self, predicate, timeout=None):
        return FakeExpectResponseContext(self._candidates, predicate)


class FakeContext:
    def __init__(self, page):
        self._page = page
        self.closed = False

    def new_page(self):
        return self._page

    def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self, context):
        self._context = context
        self.closed = False

    def new_context(self):
        return self._context

    def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, browser):
        self._browser = browser

    def launch(self, headless=False):
        return self._browser


class FakePlaywrightCtx:
    def __init__(self, chromium):
        self.chromium = chromium

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _install_fake_playwright(monkeypatch, chromium):
    fake_module = types.ModuleType("playwright.sync_api")
    fake_module.sync_playwright = lambda: FakePlaywrightCtx(chromium)
    fake_module.TimeoutError = FakeTimeoutError
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_module)
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))


def _build_chain(candidates=()):
    page = FakePage(candidates)
    context = FakeContext(page)
    browser = FakeBrowser(context)
    chromium = FakeChromium(browser)
    return chromium, browser, context, page


SUCCESS_BODY = {"id_token": "id1", "refresh_token": "rt1", "user_id": "u1", "expires_in": "3600"}


# --- capture_credentials_via_browser ------------------------------------------------


def test_capture_success_extracts_api_key_refresh_token_and_user_id(monkeypatch):
    response = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=test-api-key", json_body=SUCCESS_BODY)
    chromium, browser, context, page = _build_chain(candidates=[response])
    _install_fake_playwright(monkeypatch, chromium)

    creds = setup_auth.capture_credentials_via_browser(timeout_seconds=5)

    assert creds.firebase_api_key == "test-api-key"
    assert creds.firebase_refresh_token == "rt1"
    assert creds.firebase_user_id == "u1"
    assert page.goto_called_with == setup_auth.DESKBIRD_LOGIN_URL


def test_capture_closes_browser_and_context_on_success(monkeypatch):
    response = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=k", json_body=SUCCESS_BODY)
    chromium, browser, context, page = _build_chain(candidates=[response])
    _install_fake_playwright(monkeypatch, chromium)

    setup_auth.capture_credentials_via_browser(timeout_seconds=5)

    assert context.closed is True
    assert browser.closed is True


def test_capture_closes_browser_and_context_on_timeout(monkeypatch):
    chromium, browser, context, page = _build_chain(candidates=[])  # nothing ever matches
    _install_fake_playwright(monkeypatch, chromium)

    with pytest.raises(setup_auth.OnboardingTimeoutError):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)

    assert context.closed is True
    assert browser.closed is True


def test_capture_closes_browser_and_context_on_extraction_error(monkeypatch):
    response = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=k", status=200, bad_json=True)
    chromium, browser, context, page = _build_chain(candidates=[response])
    _install_fake_playwright(monkeypatch, chromium)

    with pytest.raises(setup_auth.OnboardingError):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)

    assert context.closed is True
    assert browser.closed is True


def test_capture_missing_token_fields_raises_onboarding_error(monkeypatch):
    response = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=k", json_body={"id_token": "id1"})
    chromium, browser, context, page = _build_chain(candidates=[response])
    _install_fake_playwright(monkeypatch, chromium)

    with pytest.raises(setup_auth.OnboardingError, match="expected token fields"):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)


def test_capture_missing_key_param_raises_onboarding_error(monkeypatch):
    response = FakeResponse(url=FIREBASE_REFRESH_URL, json_body=SUCCESS_BODY)  # no ?key=...
    chromium, browser, context, page = _build_chain(candidates=[response])
    _install_fake_playwright(monkeypatch, chromium)

    with pytest.raises(setup_auth.OnboardingError, match="key"):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)


def test_capture_raises_when_playwright_not_installed(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    with pytest.raises(setup_auth.OnboardingError, match="Playwright is not installed"):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)


def test_capture_skips_failed_response_and_waits_for_successful_one(monkeypatch):
    """Regression: a failed (non-200) refresh response arriving first must
    not abort capture — the real success response that follows should still
    be picked up."""
    failed = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=test-api-key", status=400, json_body={"error": "x"})
    success = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=test-api-key", status=200, json_body=SUCCESS_BODY)
    chromium, browser, context, page = _build_chain(candidates=[failed, success])
    _install_fake_playwright(monkeypatch, chromium)

    creds = setup_auth.capture_credentials_via_browser(timeout_seconds=5)

    assert creds.firebase_refresh_token == "rt1"


def test_capture_times_out_when_only_failed_responses_arrive(monkeypatch):
    failed = FakeResponse(url=f"{FIREBASE_REFRESH_URL}?key=k", status=400, json_body={"error": "x"})
    chromium, browser, context, page = _build_chain(candidates=[failed])
    _install_fake_playwright(monkeypatch, chromium)

    with pytest.raises(setup_auth.OnboardingTimeoutError):
        setup_auth.capture_credentials_via_browser(timeout_seconds=1)


# --- HAR import: synthetic HAR fixtures (never real captured data) -----------------


def _har_entry(
    *,
    method="POST",
    url=None,
    status=200,
    grant_type="refresh_token",
    query_key="test-api-key",
    body=None,
    encoding=None,
):
    url = url or FIREBASE_REFRESH_URL
    query_string = [{"name": "key", "value": query_key}] if query_key is not None else []
    full_url = url + (f"?key={query_key}" if query_key is not None else "")
    post_params = [{"name": "grant_type", "value": grant_type}] if grant_type is not None else []

    content = {"mimeType": "application/json"}
    if body is not None:
        text = json.dumps(body) if not isinstance(body, str) else body
        if encoding == "base64":
            text = base64.b64encode(text.encode("utf-8")).decode("ascii")
            content["encoding"] = "base64"
        content["text"] = text

    return {
        "request": {
            "method": method,
            "url": full_url,
            "queryString": query_string,
            "postData": {"mimeType": "application/x-www-form-urlencoded", "params": post_params},
        },
        "response": {"status": status, "content": content},
    }


def _write_har(tmp_path, entries, name="capture.har"):
    path = tmp_path / name
    path.write_text(json.dumps({"log": {"entries": entries}}), encoding="utf-8")
    return str(path)


def test_extract_credentials_from_har_success(tmp_path):
    har_path = _write_har(tmp_path, [_har_entry(body=SUCCESS_BODY)])

    creds = setup_auth.extract_credentials_from_har(har_path)

    assert creds.firebase_api_key == "test-api-key"
    assert creds.firebase_refresh_token == "rt1"
    assert creds.firebase_user_id == "u1"


def test_extract_credentials_from_har_ignores_failed_response(tmp_path):
    failed = _har_entry(status=400, body={"error": {"message": "INVALID"}})
    success = _har_entry(body=SUCCESS_BODY)
    har_path = _write_har(tmp_path, [failed, success])

    creds = setup_auth.extract_credentials_from_har(har_path)

    assert creds.firebase_refresh_token == "rt1"


def test_extract_credentials_from_har_ignores_other_calls_in_har(tmp_path):
    other = _har_entry(
        url="https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken",
        body={"idToken": "x", "refreshToken": "y"},
    )
    options = _har_entry(method="OPTIONS", body=SUCCESS_BODY)
    success = _har_entry(body=SUCCESS_BODY)
    har_path = _write_har(tmp_path, [other, options, success])

    creds = setup_auth.extract_credentials_from_har(har_path)

    assert creds.firebase_refresh_token == "rt1"


def test_extract_credentials_from_har_multiple_refresh_calls_uses_first_match(tmp_path):
    first = _har_entry(body=SUCCESS_BODY, query_key="first-key")
    second = _har_entry(
        body={"id_token": "id2", "refresh_token": "rt2", "user_id": "u2", "expires_in": "3600"},
        query_key="second-key",
    )
    har_path = _write_har(tmp_path, [first, second])

    creds = setup_auth.extract_credentials_from_har(har_path)

    assert creds.firebase_refresh_token == "rt1"
    assert creds.firebase_api_key == "first-key"


def test_extract_credentials_from_har_base64_encoded_body(tmp_path):
    har_path = _write_har(tmp_path, [_har_entry(body=SUCCESS_BODY, encoding="base64")])

    creds = setup_auth.extract_credentials_from_har(har_path)

    assert creds.firebase_refresh_token == "rt1"


def test_extract_credentials_from_har_missing_api_key(tmp_path):
    har_path = _write_har(tmp_path, [_har_entry(body=SUCCESS_BODY, query_key=None)])

    with pytest.raises(setup_auth.OnboardingError, match="key"):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_missing_refresh_token(tmp_path):
    body = {"id_token": "id1", "user_id": "u1", "expires_in": "3600"}
    har_path = _write_har(tmp_path, [_har_entry(body=body)])

    with pytest.raises(setup_auth.OnboardingError, match="expected token fields"):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_missing_user_id(tmp_path):
    body = {"id_token": "id1", "refresh_token": "rt1", "expires_in": "3600"}
    har_path = _write_har(tmp_path, [_har_entry(body=body)])

    with pytest.raises(setup_auth.OnboardingError, match="expected token fields"):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_invalid_har_file_json(tmp_path):
    path = tmp_path / "broken.har"
    path.write_text("not json at all", encoding="utf-8")

    with pytest.raises(setup_auth.OnboardingError, match="not valid JSON"):
        setup_auth.extract_credentials_from_har(str(path))


def test_extract_credentials_from_har_invalid_response_body_json(tmp_path):
    har_path = _write_har(tmp_path, [_har_entry(body="not-json-either")])

    with pytest.raises(setup_auth.OnboardingError):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_unexpected_response_structure(tmp_path):
    har_path = _write_har(tmp_path, [_har_entry(body=["unexpected", "list", "shape"])])

    with pytest.raises(setup_auth.OnboardingError, match="expected token fields"):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_no_matching_entry(tmp_path):
    other = _har_entry(
        url="https://identitytoolkit.googleapis.com/v1/accounts:lookup",
        body={"kind": "x", "users": []},
    )
    har_path = _write_har(tmp_path, [other])

    with pytest.raises(setup_auth.OnboardingError, match="No successful Firebase token-refresh call"):
        setup_auth.extract_credentials_from_har(har_path)


def test_extract_credentials_from_har_file_not_found(tmp_path):
    missing_path = str(tmp_path / "does-not-exist.har")

    with pytest.raises(setup_auth.OnboardingError, match="Could not read HAR file"):
        setup_auth.extract_credentials_from_har(missing_path)


def test_har_import_errors_never_leak_token_values(tmp_path):
    # drop one required field so extraction fails, and confirm the error never echoes the others
    broken_body = {"id_token": "id1", "user_id": "super-secret-uid"}
    har_path = _write_har(tmp_path, [_har_entry(body=broken_body, query_key="super-secret-key")])

    with pytest.raises(setup_auth.OnboardingError) as exc_info:
        setup_auth.extract_credentials_from_har(har_path)

    assert "super-secret-key" not in str(exc_info.value)
    assert "super-secret-uid" not in str(exc_info.value)


# --- main(): --har CLI branching ----------------------------------------------------


def test_main_har_flag_uses_har_import_and_skips_browser_capture(monkeypatch):
    creds = _creds()
    extract_mock = MagicMock(return_value=creds)
    browser_mock = MagicMock()
    monkeypatch.setattr(setup_auth, "extract_credentials_from_har", extract_mock)
    monkeypatch.setattr(setup_auth, "capture_credentials_via_browser", browser_mock)
    monkeypatch.setattr(setup_auth, "validate_credentials", lambda credentials: credentials)
    guide_mock = MagicMock(return_value=0)
    monkeypatch.setattr(setup_auth, "guide_secret_storage", guide_mock)

    exit_code = setup_auth.main(["--har", "some/path.har"])

    assert exit_code == 0
    extract_mock.assert_called_once_with("some/path.har")
    browser_mock.assert_not_called()
    guide_mock.assert_called_once_with(creds)


def test_main_har_import_failure_reported(monkeypatch, capsys):
    def _raise(path):
        raise setup_auth.OnboardingError("No successful Firebase token-refresh call was found in the HAR file.")

    monkeypatch.setattr(setup_auth, "extract_credentials_from_har", _raise)

    exit_code = setup_auth.main(["--har", "some/path.har"])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "HAR import failed" in captured.err


def test_main_har_flow_passes_validated_credentials_to_secret_storage(tmp_path, monkeypatch):
    """End-to-end: HAR import -> real validate_credentials (with rotation) ->
    guide_secret_storage receives the rotated credentials, same as the
    interactive onboarding path."""
    har_path = _write_har(tmp_path, [_har_entry(body=SUCCESS_BODY, query_key="key")])

    @responses.activate
    def run():
        responses.add(
            responses.POST,
            FIREBASE_REFRESH_URL,
            json={"id_token": "id2", "refresh_token": "rotated-rt", "user_id": "u1", "expires_in": "3600"},
            status=200,
        )
        received = {}

        def fake_guide(credentials):
            received["creds"] = credentials
            return 0

        monkeypatch.setattr(setup_auth, "guide_secret_storage", fake_guide)
        exit_code = setup_auth.main(["--har", har_path])
        assert exit_code == 0
        assert received["creds"].firebase_refresh_token == "rotated-rt"

    run()


# --- validate_credentials (reuses existing FirebaseAuthClient) ----------------------


@responses.activate
def test_validate_credentials_success_returns_same_credentials_when_not_rotated():
    responses.add(responses.POST, FIREBASE_REFRESH_URL, json=SUCCESS_BODY, status=200)
    creds = setup_auth.CapturedCredentials(
        firebase_api_key="key", firebase_refresh_token="rt1", firebase_user_id="u1"
    )

    validated = setup_auth.validate_credentials(creds)

    assert validated is creds


@responses.activate
def test_validate_credentials_uses_rotated_refresh_token():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={"id_token": "id2", "refresh_token": "rotated-rt", "user_id": "u1", "expires_in": "3600"},
        status=200,
    )
    creds = setup_auth.CapturedCredentials(
        firebase_api_key="key", firebase_refresh_token="original-rt", firebase_user_id="u1"
    )

    validated = setup_auth.validate_credentials(creds)

    assert validated.firebase_refresh_token == "rotated-rt"
    assert validated.firebase_api_key == "key"
    assert validated.firebase_user_id == "u1"
    assert validated is not creds


@responses.activate
def test_validate_credentials_user_id_mismatch_raises_and_does_not_leak():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={"id_token": "id2", "refresh_token": "rt2", "user_id": "different-user", "expires_in": "3600"},
        status=200,
    )
    creds = setup_auth.CapturedCredentials(
        firebase_api_key="key", firebase_refresh_token="rt1", firebase_user_id="u1"
    )

    with pytest.raises(setup_auth.UserIdMismatchError) as exc_info:
        setup_auth.validate_credentials(creds)

    assert "different-user" not in str(exc_info.value)
    assert "rt1" not in str(exc_info.value)
    assert "rt2" not in str(exc_info.value)


@responses.activate
def test_validate_credentials_invalid_token_raises():
    responses.add(
        responses.POST,
        FIREBASE_REFRESH_URL,
        json={"error": {"message": "INVALID_REFRESH_TOKEN"}},
        status=400,
    )
    creds = setup_auth.CapturedCredentials(
        firebase_api_key="key", firebase_refresh_token="bad-token", firebase_user_id="u1"
    )

    with pytest.raises(setup_auth.AuthenticationError):
        setup_auth.validate_credentials(creds)


# --- GitHub CLI availability/auth ----------------------------------------------------


def test_gh_is_available_false_when_not_on_path(monkeypatch):
    monkeypatch.setattr(setup_auth.shutil, "which", lambda name: None)
    assert setup_auth.gh_is_available() is False


def test_gh_is_available_true_when_on_path(monkeypatch):
    monkeypatch.setattr(setup_auth.shutil, "which", lambda name: "C:/gh.exe")
    assert setup_auth.gh_is_available() is True


def test_gh_is_authenticated_true_on_zero_exit(monkeypatch):
    monkeypatch.setattr(
        setup_auth.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr="")
    )
    assert setup_auth.gh_is_authenticated() is True


def test_gh_is_authenticated_false_on_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        setup_auth.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="")
    )
    assert setup_auth.gh_is_authenticated() is False


def test_gh_is_authenticated_false_when_gh_missing(monkeypatch):
    def _raise(*a, **k):
        raise FileNotFoundError()

    monkeypatch.setattr(setup_auth.subprocess, "run", _raise)
    assert setup_auth.gh_is_authenticated() is False


def test_set_github_secret_success(monkeypatch):
    calls = []

    def fake_run(args, input=None, text=None, capture_output=None, timeout=None):
        calls.append((args, input))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(setup_auth.subprocess, "run", fake_run)

    assert setup_auth.set_github_secret("FIREBASE_API_KEY", "secret-value") is True
    args, sent_input = calls[0]
    assert "secret-value" not in args  # never as a CLI argument
    assert sent_input == "secret-value"  # only via stdin


def test_set_github_secret_failure(monkeypatch):
    monkeypatch.setattr(
        setup_auth.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="")
    )
    assert setup_auth.set_github_secret("FIREBASE_API_KEY", "value") is False


# --- set_github_secret_with_retry ----------------------------------------------------


def test_set_github_secret_with_retry_succeeds_after_transient_failures(monkeypatch):
    attempts = []

    def fake_set(name, value):
        attempts.append(1)
        return len(attempts) == 3  # fails twice, then succeeds

    monkeypatch.setattr(setup_auth, "set_github_secret", fake_set)
    monkeypatch.setattr(setup_auth.time, "sleep", lambda seconds: None)

    assert setup_auth.set_github_secret_with_retry("NAME", "value", attempts=3) is True
    assert len(attempts) == 3


def test_set_github_secret_with_retry_gives_up_after_max_attempts(monkeypatch):
    monkeypatch.setattr(setup_auth, "set_github_secret", lambda name, value: False)
    monkeypatch.setattr(setup_auth.time, "sleep", lambda seconds: None)

    assert setup_auth.set_github_secret_with_retry("NAME", "value", attempts=3) is False


# --- guide_secret_storage orchestration ----------------------------------------------


def _creds(**overrides):
    defaults = dict(firebase_api_key="key-val", firebase_refresh_token="token-val", firebase_user_id="u1")
    defaults.update(overrides)
    return setup_auth.CapturedCredentials(**defaults)


def test_guide_secret_storage_falls_back_when_gh_unavailable(monkeypatch):
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: False)
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    exit_code = setup_auth.guide_secret_storage(_creds())

    assert exit_code == 0


def test_guide_secret_storage_falls_back_when_gh_not_authenticated(monkeypatch):
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: True)
    monkeypatch.setattr(setup_auth, "gh_is_authenticated", lambda: False)
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    exit_code = setup_auth.guide_secret_storage(_creds())

    assert exit_code == 0


def test_guide_secret_storage_sets_secrets_on_confirmation(monkeypatch):
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: True)
    monkeypatch.setattr(setup_auth, "gh_is_authenticated", lambda: True)
    monkeypatch.setattr(setup_auth, "detect_repo_label", lambda: "me/deskbird-automation")
    monkeypatch.setattr(setup_auth, "secret_exists", lambda name: False)
    set_calls = []
    monkeypatch.setattr(
        setup_auth,
        "set_github_secret_with_retry",
        lambda name, value: set_calls.append((name, value)) or True,
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")

    exit_code = setup_auth.guide_secret_storage(_creds())

    assert exit_code == 0
    assert ("FIREBASE_API_KEY", "key-val") in set_calls
    assert ("DESKBIRD_FIREBASE_REFRESH_TOKEN", "token-val") in set_calls


def test_guide_secret_storage_skips_without_confirmation(monkeypatch):
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: True)
    monkeypatch.setattr(setup_auth, "gh_is_authenticated", lambda: True)
    monkeypatch.setattr(setup_auth, "detect_repo_label", lambda: None)
    monkeypatch.setattr(setup_auth, "secret_exists", lambda name: None)
    monkeypatch.setattr(setup_auth, "set_github_secret_with_retry", MagicMock())
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")

    exit_code = setup_auth.guide_secret_storage(_creds())

    assert exit_code == 1
    setup_auth.set_github_secret_with_retry.assert_not_called()


def test_guide_secret_storage_partial_failure_reports_which_secret_failed(monkeypatch, capsys):
    """Regression: a partially-failed update (one secret OK, one not) must
    be clearly reported per secret, with no atomicity claimed."""
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: True)
    monkeypatch.setattr(setup_auth, "gh_is_authenticated", lambda: True)
    monkeypatch.setattr(setup_auth, "detect_repo_label", lambda: None)
    monkeypatch.setattr(setup_auth, "secret_exists", lambda name: True)
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")

    def fake_retry(name, value):
        return name == "FIREBASE_API_KEY"  # first succeeds, second fails

    monkeypatch.setattr(setup_auth, "set_github_secret_with_retry", fake_retry)

    exit_code = setup_auth.guide_secret_storage(_creds())

    assert exit_code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "FIREBASE_API_KEY: OK" in combined
    assert "DESKBIRD_FIREBASE_REFRESH_TOKEN: NOT set" in combined
    assert "not transactional" in combined.lower()


# --- clipboard: forced clear, verification, Ctrl+C, warnings ------------------------


def test_manual_instructions_clears_clipboard_on_keyboard_interrupt(monkeypatch):
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    clear_mock = MagicMock(return_value=True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", clear_mock)

    def raise_interrupt(prompt=""):
        raise KeyboardInterrupt()

    monkeypatch.setattr("builtins.input", raise_interrupt)

    with pytest.raises(KeyboardInterrupt):
        setup_auth.manual_secret_instructions("FIREBASE_API_KEY", "secret-value", repo_label=None)

    clear_mock.assert_called_once()


def test_manual_instructions_warns_when_clear_not_confirmed(monkeypatch, capsys):
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: None)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    setup_auth.manual_secret_instructions("FIREBASE_API_KEY", "secret-value", repo_label=None)

    captured = capsys.readouterr()
    assert "could not be verified" in (captured.out + captured.err).lower()


def test_manual_instructions_warns_when_clear_confirmed_failed(monkeypatch, capsys):
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    setup_auth.manual_secret_instructions("FIREBASE_API_KEY", "secret-value", repo_label=None)

    captured = capsys.readouterr()
    assert "clear it yourself" in (captured.out + captured.err).lower()


def test_manual_instructions_confirms_success_when_verified(monkeypatch, capsys):
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    setup_auth.manual_secret_instructions("FIREBASE_API_KEY", "secret-value", repo_label=None)

    captured = capsys.readouterr()
    assert "confirmed empty" in captured.out.lower()


def test_manual_instructions_warns_about_clipboard_history(monkeypatch, capsys):
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    setup_auth.manual_secret_instructions("FIREBASE_API_KEY", "secret-value", repo_label=None)

    captured = capsys.readouterr()
    assert "clipboard history" in captured.out.lower() or "clipboard manager" in captured.out.lower()


def test_clear_clipboard_and_verify_true_when_empty(monkeypatch):
    monkeypatch.setattr(setup_auth, "clear_clipboard", lambda: True)
    monkeypatch.setattr(setup_auth, "_read_clipboard", lambda: "")
    assert setup_auth.clear_clipboard_and_verify() is True


def test_clear_clipboard_and_verify_false_when_clip_command_fails(monkeypatch):
    monkeypatch.setattr(setup_auth, "clear_clipboard", lambda: False)
    assert setup_auth.clear_clipboard_and_verify() is False


def test_clear_clipboard_and_verify_false_when_still_has_content(monkeypatch):
    monkeypatch.setattr(setup_auth, "clear_clipboard", lambda: True)
    monkeypatch.setattr(setup_auth, "_read_clipboard", lambda: "still-there")
    assert setup_auth.clear_clipboard_and_verify() is False


def test_clear_clipboard_and_verify_none_when_unverifiable(monkeypatch):
    monkeypatch.setattr(setup_auth, "clear_clipboard", lambda: True)
    monkeypatch.setattr(setup_auth, "_read_clipboard", lambda: None)
    assert setup_auth.clear_clipboard_and_verify() is None


# --- security: no token value ever reaches stdout/stderr/logs -----------------------


def test_main_never_prints_token_values(monkeypatch, capsys, caplog):
    creds = _creds(firebase_api_key="super-secret-api-key", firebase_refresh_token="super-secret-refresh-token")
    monkeypatch.setattr(setup_auth, "capture_credentials_via_browser", lambda timeout_seconds: creds)
    monkeypatch.setattr(setup_auth, "validate_credentials", lambda credentials: credentials)
    monkeypatch.setattr(setup_auth, "guide_secret_storage", lambda credentials: 0)

    exit_code = setup_auth.main([])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "super-secret-api-key" not in captured.out
    assert "super-secret-api-key" not in captured.err
    assert "super-secret-refresh-token" not in captured.out
    assert "super-secret-refresh-token" not in captured.err
    assert "super-secret-api-key" not in caplog.text
    assert "super-secret-refresh-token" not in caplog.text


def test_main_validation_failure_never_leaks_token(monkeypatch, capsys):
    creds = _creds(firebase_api_key="super-secret-api-key", firebase_refresh_token="super-secret-refresh-token")
    monkeypatch.setattr(setup_auth, "capture_credentials_via_browser", lambda timeout_seconds: creds)

    def _raise(credentials):
        raise setup_auth.AuthenticationError("Firebase token refresh failed with HTTP 400: INVALID_REFRESH_TOKEN")

    monkeypatch.setattr(setup_auth, "validate_credentials", _raise)

    exit_code = setup_auth.main([])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "super-secret-api-key" not in captured.out
    assert "super-secret-api-key" not in captured.err
    assert "super-secret-refresh-token" not in captured.out
    assert "super-secret-refresh-token" not in captured.err


def test_main_user_id_mismatch_never_leaks_token(monkeypatch, capsys):
    creds = _creds(firebase_api_key="super-secret-api-key", firebase_refresh_token="super-secret-refresh-token")
    monkeypatch.setattr(setup_auth, "capture_credentials_via_browser", lambda timeout_seconds: creds)

    def _raise(credentials):
        raise setup_auth.UserIdMismatchError("user_id mismatch")

    monkeypatch.setattr(setup_auth, "validate_credentials", _raise)

    exit_code = setup_auth.main([])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "super-secret-api-key" not in captured.out + captured.err
    assert "super-secret-refresh-token" not in captured.out + captured.err


def test_guide_secret_storage_never_prints_values(monkeypatch, capsys):
    monkeypatch.setattr(setup_auth, "gh_is_available", lambda: False)
    monkeypatch.setattr(setup_auth, "copy_to_clipboard", lambda value: True)
    monkeypatch.setattr(setup_auth, "clear_clipboard_and_verify", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    creds = _creds(firebase_api_key="super-secret-api-key", firebase_refresh_token="super-secret-refresh-token")
    setup_auth.guide_secret_storage(creds)

    captured = capsys.readouterr()
    assert "super-secret-api-key" not in captured.out
    assert "super-secret-refresh-token" not in captured.out


def test_captured_credentials_repr_and_str_are_redacted():
    creds = _creds(firebase_api_key="key-val", firebase_refresh_token="token-val", firebase_user_id="user-val")

    assert "key-val" not in repr(creds)
    assert "token-val" not in repr(creds)
    assert "user-val" not in repr(creds)
    assert "key-val" not in str(creds)
    assert "token-val" not in str(creds)
    assert "user-val" not in str(creds)
