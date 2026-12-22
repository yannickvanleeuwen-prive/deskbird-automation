"""One-time, interactive Deskbird/Firebase onboarding.

Deskbird's sign-in page (confirmed by navigating to it) offers "Continue
with Microsoft", "Continue with Google", and a business-email option.
Clicking "Continue with Microsoft" redirects to
`login.microsoftonline.com/common/oauth2/v2.0/authorize` (OAuth2
Authorization Code + PKCE against Microsoft Entra ID), with the
`redirect_uri` pointing at Deskbird's own backend
(`api.deskbird.app/v2/auth/oAuthRedirectHandler`). That backend, not the
browser, exchanges the code and mints Firebase credentials server-side —
there is no confirmed client-side Firebase `signInWithIdp`/custom-token
contract to script against. Scripting the Microsoft login itself (likely
involving MFA / conditional access on a corporate tenant) would not be safe
or reliable either.

So this module does not script any login step. It opens a real, disposable
browser window to Deskbird's sign-in page, lets the user complete whatever
login Deskbird actually requires themselves, and passively watches network
traffic for the one call this automation already has a confirmed contract
for: `POST https://securetoken.googleapis.com/v1/token`, returning
`id_token`/`refresh_token` (the same endpoint `auth.py` already uses to
refresh). No endpoint or response field is assumed beyond what has already
been observed.

As an alternative to a fresh interactive login, `--har <path>` reads an
existing HAR export and looks for that exact same call: `POST
securetoken.googleapis.com/v1/token`, HTTP 200, `grant_type=refresh_token`,
with `refresh_token`/`id_token`/`user_id` all taken from that one successful
response. Any other call in the HAR (a failed refresh attempt, or a
different Firebase/Deskbird endpoint such as `signInWithCustomToken` or
`accounts:lookup`) is ignored; nothing is ever combined across two
different request/response pairs. The HAR file is only ever opened for
reading, never copied, modified, or deleted, and its contents are never
logged.

Security properties (see README "One-time authentication setup"):
  - No password, MFA code, or other credential is ever requested or read by
    this script; the user types them directly into the real sign-in pages.
  - The captured API key and refresh token are never written to stdout,
    stderr, a log, a file, or an exception message, and never passed as a
    command-line argument.
  - The browser context is created in-memory only (`new_context()`, not
    `launch_persistent_context()`); no profile, cookies, storage state, HAR
    file, or screenshot is ever written to disk. The browser and context are
    always closed via `finally`, even on error.
"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, urlparse

from .auth import FIREBASE_REFRESH_URL, AuthenticationError, FirebaseAuthClient

DESKBIRD_LOGIN_URL = "https://app.deskbird.com/sign-in"

DEFAULT_CAPTURE_TIMEOUT_SECONDS = 300

ONBOARDING_INSTRUCTIONS = """
A browser window has opened to Deskbird's sign-in page.

Log in yourself, however Deskbird asks (e.g. "Continue with Microsoft",
including any MFA prompt). This script never reads your password, MFA code,
or any other credential — it only watches network traffic for the Firebase
token-refresh call Deskbird's own app makes once you're signed in.

If nothing is captured shortly after you reach your Deskbird dashboard, try
reloading the Deskbird page once.
""".strip()


class OnboardingError(Exception):
    """Raised when onboarding fails before a token could be captured, for a
    reason other than a timeout."""


class OnboardingTimeoutError(OnboardingError):
    """Raised when no matching Firebase token-refresh response was observed
    within the allotted time."""


@dataclass(frozen=True)
class CapturedCredentials:
    firebase_api_key: str
    firebase_refresh_token: str
    firebase_user_id: str

    def __repr__(self) -> str:  # never let a stray print/log leak the values
        return "CapturedCredentials(firebase_api_key=***, firebase_refresh_token=***, firebase_user_id=***)"

    __str__ = __repr__


class UserIdMismatchError(OnboardingError):
    """Raised when validating the captured refresh token returns a
    different user_id than the one captured during onboarding — a sign the
    response belonged to a different account/session than expected."""


def _is_firebase_refresh_response(response) -> bool:
    # Only a genuinely successful (HTTP 200) response is accepted: an
    # earlier failed/retried refresh attempt to this same URL must not stop
    # the wait early, so the real success response (if one follows) can
    # still be captured.
    return (
        response.request.method == "POST"
        and response.url.startswith(FIREBASE_REFRESH_URL)
        and response.status == 200
    )


def capture_credentials_via_browser(
    timeout_seconds: int = DEFAULT_CAPTURE_TIMEOUT_SECONDS,
) -> CapturedCredentials:
    """Open a disposable browser, let the user sign in, and capture the
    Firebase API key + refresh token from the first matching
    securetoken.googleapis.com/v1/token response."""
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise OnboardingError(
            "Playwright is not installed. This is only needed for one-time onboarding: "
            "pip install -r requirements-setup.txt && playwright install chromium"
        ) from exc

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            context = browser.new_context()  # in-memory only: no profile/cookies/storage on disk
            try:
                page = context.new_page()
                page.goto(DESKBIRD_LOGIN_URL)
                print(ONBOARDING_INSTRUCTIONS)

                try:
                    with page.expect_response(
                        _is_firebase_refresh_response, timeout=timeout_seconds * 1000
                    ) as response_info:
                        pass
                    response = response_info.value
                except PlaywrightTimeoutError as exc:
                    raise OnboardingTimeoutError(
                        f"No Firebase token-refresh call observed within {timeout_seconds}s."
                    ) from exc

                return _extract_credentials(response)
            finally:
                context.close()
        finally:
            browser.close()


def _credentials_from_body(body, api_key: Optional[str]) -> CapturedCredentials:
    """Build CapturedCredentials from an already-parsed JSON response body and
    the API key taken from that same response's URL. Shared by both the
    interactive browser capture and the HAR import path, so the two never
    duplicate this validation."""
    missing = [field for field in ("refresh_token", "id_token", "user_id") if field not in body]
    if missing:
        raise OnboardingError(f"Captured response did not contain the expected token fields: {missing}.")

    if not api_key:
        raise OnboardingError("Captured response URL did not contain the expected 'key' parameter.")

    return CapturedCredentials(
        firebase_api_key=api_key,
        firebase_refresh_token=body["refresh_token"],
        firebase_user_id=body["user_id"],
    )


def _extract_credentials(response) -> CapturedCredentials:
    try:
        body = response.json()
    except Exception as exc:
        raise OnboardingError("Captured response body was not valid JSON.") from exc

    api_key = parse_qs(urlparse(response.url).query).get("key", [None])[0]
    return _credentials_from_body(body, api_key)


# --- HAR import ---------------------------------------------------------------------


def _har_entry_is_firebase_refresh(entry: dict) -> bool:
    request = entry.get("request") or {}
    response = entry.get("response") or {}

    if request.get("method") != "POST":
        return False
    if not str(request.get("url", "")).startswith(FIREBASE_REFRESH_URL):
        return False
    if response.get("status") != 200:
        return False

    post_data = request.get("postData") or {}
    params = post_data.get("params") or []
    grant_type = next((p.get("value") for p in params if p.get("name") == "grant_type"), None)
    if grant_type is not None:
        return grant_type == "refresh_token"

    # Some HAR exporters don't split form-encoded params out; fall back to
    # the raw body text in that case.
    return "grant_type=refresh_token" in (post_data.get("text") or "")


def _har_response_body(entry: dict) -> dict:
    content = (entry.get("response") or {}).get("content") or {}
    text = content.get("text")
    if text is None:
        raise OnboardingError("Matching HAR entry had no response body recorded.")

    if content.get("encoding") == "base64":
        try:
            text = base64.b64decode(text).decode("utf-8")
        except Exception as exc:
            raise OnboardingError("Matching HAR entry's response body could not be decoded.") from exc

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise OnboardingError("Matching HAR entry's response body was not valid JSON.") from exc


def extract_credentials_from_har(har_path: str) -> CapturedCredentials:
    """Read an existing HAR export (read-only; never modified or copied) and
    extract Firebase credentials from the first successful token-refresh
    call it contains: `POST securetoken.googleapis.com/v1/token`, HTTP 200,
    `grant_type=refresh_token`, with `refresh_token`/`id_token`/`user_id` all
    taken from that one response. A failed response to the same URL, or any
    other endpoint, is ignored. Never logs HAR content; error messages stay
    generic."""
    try:
        with open(har_path, "r", encoding="utf-8") as fh:
            har = json.load(fh)
    except OSError:
        raise OnboardingError(f"Could not read HAR file at '{har_path}'.")
    except json.JSONDecodeError:
        raise OnboardingError("HAR file is not valid JSON.")

    entries = (har.get("log") or {}).get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict) or not _har_entry_is_firebase_refresh(entry):
            continue

        request = entry.get("request") or {}
        query = {q.get("name"): q.get("value") for q in request.get("queryString") or []}
        body = _har_response_body(entry)
        return _credentials_from_body(body, query.get("key"))

    raise OnboardingError(
        "No successful Firebase token-refresh call "
        f"(POST {FIREBASE_REFRESH_URL}, HTTP 200, grant_type=refresh_token) was found in the HAR file."
    )


def validate_credentials(credentials: CapturedCredentials, timeout_seconds: int = 15) -> CapturedCredentials:
    """Confirm the captured refresh token actually works, by performing a
    real refresh through the existing FirebaseAuthClient, and return the
    credentials that should actually be stored.

    Firebase may rotate the refresh token on this very call: the `TokenSet`
    this refresh returns is authoritative, not the originally captured
    value, so a rotated token is what gets returned here (and later offered
    to GitHub Secrets) rather than one that may already be superseded.

    Also verifies the refreshed `user_id` matches the one captured during
    onboarding; a mismatch raises `UserIdMismatchError` rather than silently
    proceeding with credentials for an unexpected account.

    Raises `AuthenticationError` if the refresh call itself fails. Never
    logs or echoes the token values (auth.py already redacts them, and
    user_id is never printed here either).
    """
    client = FirebaseAuthClient(
        api_key=credentials.firebase_api_key,
        refresh_token=credentials.firebase_refresh_token,
        timeout_seconds=timeout_seconds,
    )
    token_set = client.refresh()

    if token_set.user_id != credentials.firebase_user_id:
        raise UserIdMismatchError(
            "The validated token's user_id does not match the one captured during onboarding; "
            "aborting rather than storing credentials for an unexpected account."
        )

    if token_set.refresh_token == credentials.firebase_refresh_token:
        return credentials

    return CapturedCredentials(
        firebase_api_key=credentials.firebase_api_key,
        firebase_refresh_token=token_set.refresh_token,
        firebase_user_id=credentials.firebase_user_id,
    )


# --- GitHub CLI / secrets storage -------------------------------------------------


def gh_is_available() -> bool:
    return shutil.which("gh") is not None


def gh_is_authenticated() -> bool:
    try:
        result = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def detect_repo_label() -> Optional[str]:
    try:
        result = subprocess.run(
            ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    label = result.stdout.strip()
    return label or None


def secret_exists(name: str) -> Optional[bool]:
    try:
        result = subprocess.run(
            ["gh", "secret", "list", "--json", "name"], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        items = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return any(item.get("name") == name for item in items)


def set_github_secret(name: str, value: str) -> bool:
    """Set a repository secret via stdin (never as a CLI argument). Returns
    success/failure only; the command's own stdout/stderr is never relayed,
    so nothing it might unexpectedly echo can leak the value."""
    try:
        result = subprocess.run(
            ["gh", "secret", "set", name], input=value, text=True, capture_output=True, timeout=30
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def set_github_secret_with_retry(name: str, value: str, attempts: int = 3, backoff_seconds: float = 1.0) -> bool:
    """Retry a transient `gh secret set` failure a few times before giving
    up. This does not make the two secret updates atomic — they remain two
    independent GitHub API calls regardless."""
    for attempt in range(1, attempts + 1):
        if set_github_secret(name, value):
            return True
        if attempt < attempts:
            time.sleep(backoff_seconds * attempt)
    return False


def copy_to_clipboard(value: str) -> bool:
    try:
        subprocess.run(["clip"], input=value, text=True, check=True, timeout=15)
        return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False


def clear_clipboard() -> bool:
    try:
        subprocess.run(["clip"], input="", text=True, check=True, timeout=15)
        return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False


def _read_clipboard() -> Optional[str]:
    """Best-effort clipboard readback, used only to verify it was cleared.
    Returns None when this cannot be determined (no tkinter, or any other
    failure) rather than guessing."""
    try:
        import tkinter
    except ImportError:
        return None
    try:
        root = tkinter.Tk()
    except Exception:
        return None
    try:
        root.withdraw()
        return root.clipboard_get()
    except tkinter.TclError:
        return ""  # an empty clipboard raises TclError in tkinter
    except Exception:
        return None
    finally:
        root.destroy()


def clear_clipboard_and_verify() -> Optional[bool]:
    """Clear the clipboard and try to confirm it worked.

    Returns True if clearing was confirmed, False if it is confirmed to
    have failed (the `clip` command itself failed, or the clipboard still
    holds something afterwards), or None if this could not be verified
    either way (e.g. no tkinter available to read the clipboard back)."""
    if not clear_clipboard():
        return False
    content = _read_clipboard()
    if content is None:
        return None
    return content == ""


def confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in {"y", "yes"}


def manual_secret_instructions(name: str, value: str, repo_label: Optional[str]) -> None:
    where = f" ({repo_label})" if repo_label else ""
    if not copy_to_clipboard(value):
        print(
            f"Could not access the clipboard to transfer '{name}' safely. "
            "Set it manually via GitHub's web UI (Settings -> Secrets and variables -> Actions) "
            "using another secure method of your own to move the value there."
        )
        return

    print(f"Copied the value for '{name}' to your clipboard (never printed to this terminal).")
    print(
        "Warning: Windows Clipboard History (Win+V) or any third-party clipboard manager "
        "may retain this value even after the clipboard itself is cleared below. "
        "Clear it from there too if either is enabled."
    )
    print(f"Go to GitHub{where} -> Settings -> Secrets and variables -> Actions")
    print(f"-> New repository secret -> name it exactly '{name}' -> paste -> Add secret.")
    try:
        input("Press Enter here once you've saved it, to clear your clipboard... ")
    finally:
        status = clear_clipboard_and_verify()
        if status is True:
            print(f"Clipboard cleared for '{name}' (confirmed empty).")
        elif status is False:
            print(
                f"Clipboard clear for '{name}' may have failed — please clear it yourself now.",
                file=sys.stderr,
            )
        else:
            print(
                f"Clipboard clear command was sent for '{name}', but this could not be verified — "
                "please check your clipboard yourself.",
                file=sys.stderr,
            )


def _print_secret_summary(results: dict[str, bool]) -> None:
    print("Secret update summary (two separate GitHub API calls — not transactional):")
    for name, ok in results.items():
        print(f"  - {name}: {'OK' if ok else 'NOT set'}")
    if any(results.values()) and not all(results.values()):
        print(
            "Warning: only some secrets were updated this run. FIREBASE_API_KEY and "
            "DESKBIRD_FIREBASE_REFRESH_TOKEN must correspond to the same captured session — "
            "verify both are current before relying on the scheduled workflows.",
            file=sys.stderr,
        )


def guide_secret_storage(credentials: CapturedCredentials) -> int:
    secrets = (
        ("FIREBASE_API_KEY", credentials.firebase_api_key),
        ("DESKBIRD_FIREBASE_REFRESH_TOKEN", credentials.firebase_refresh_token),
    )

    if not gh_is_available():
        print("GitHub CLI ('gh') was not found. Falling back to manual instructions.")
        for name, value in secrets:
            manual_secret_instructions(name, value, repo_label=None)
        return 0

    if not gh_is_authenticated():
        print("GitHub CLI is installed but not authenticated ('gh auth login' first). Falling back to manual instructions.")
        for name, value in secrets:
            manual_secret_instructions(name, value, repo_label=None)
        return 0

    repo_label = detect_repo_label()
    results: dict[str, bool] = {}
    for name, value in secrets:
        exists = secret_exists(name)
        verb = "Overwrite" if exists else "Create"
        where = f" in {repo_label}" if repo_label else ""
        if not confirm(f"{verb} GitHub secret '{name}'{where}? [y/N] "):
            print(f"Skipped '{name}'.")
            results[name] = False
            continue
        if set_github_secret_with_retry(name, value):
            print(f"Secret '{name}' set successfully.")
            results[name] = True
        else:
            print(f"Failed to set secret '{name}' via GitHub CLI after retries.", file=sys.stderr)
            manual_secret_instructions(name, value, repo_label)
            results[name] = False

    _print_secret_summary(results)
    return 0 if all(results.values()) else 1


# --- CLI entrypoint ----------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="One-time Deskbird/Firebase authentication onboarding")
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=DEFAULT_CAPTURE_TIMEOUT_SECONDS,
        help=f"How long to wait for the Firebase token-refresh call (default: {DEFAULT_CAPTURE_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--har",
        type=str,
        default=None,
        metavar="PATH",
        help=(
            "Path to an existing HAR export containing a successful Firebase "
            "token-refresh call, used instead of the interactive browser capture."
        ),
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.har:
        try:
            credentials = extract_credentials_from_har(args.har)
        except OnboardingError as exc:
            print(f"HAR import failed: {exc}", file=sys.stderr)
            return 1
        print("Found a Firebase refresh token in the HAR file. Validating it against the real refresh endpoint...")
    else:
        try:
            credentials = capture_credentials_via_browser(timeout_seconds=args.timeout_seconds)
        except OnboardingError as exc:
            print(f"Onboarding failed: {exc}", file=sys.stderr)
            return 1
        print("Captured a Firebase refresh token. Validating it against the real refresh endpoint...")

    try:
        credentials = validate_credentials(credentials)
    except (AuthenticationError, OnboardingError) as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1
    print("Validation succeeded: the captured refresh token is valid.")

    return guide_secret_storage(credentials)


if __name__ == "__main__":
    raise SystemExit(main())
