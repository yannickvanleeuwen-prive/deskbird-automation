# Deskbird Automation

Automatically books your fixed Deskbird desks every week via GitHub Actions,
with no laptop or browser needed:

| Scheduled run | Books for | Desk | zoneItemId |
|---|---|---|---|
| Every Tuesday 00:01 (Europe/Amsterdam) | The following Tuesday | Desk 4.07D | `1090573` |
| Every Friday 00:01 (Europe/Amsterdam) | The following Friday | Desk 4.14D | `1090577` |

Each booking runs 07:00–19:00 local time.

## How it works

- **Authentication**: Deskbird uses Firebase Authentication. The app exchanges
  a long-lived Firebase *refresh token* for a short-lived ID token via
  Google's public endpoint `https://securetoken.googleapis.com/v1/token`
  ([`src/deskbird_automation/auth.py`](src/deskbird_automation/auth.py)).
  This needs no browser and works unattended.
- **Booking**: a single confirmed endpoint is used,
  `POST {DESKBIRD_API_BASE_URL}/v1.2/bookings`
  ([`src/deskbird_automation/deskbird_client.py`](src/deskbird_automation/deskbird_client.py)).
- **Scheduling**: date/time math happens in `Europe/Amsterdam` local time
  (correct across the DST transition) before converting to the Unix
  millisecond timestamps the API expects
  ([`src/deskbird_automation/scheduler.py`](src/deskbird_automation/scheduler.py)).
- **Duplicate prevention**: a small JSON file, `state/bookings.json`, records
  which (desk, date) pairs have already been booked. The workflows commit
  this file back to the repository after a successful run.
- **Notifications**: optional SMTP email for every important outcome
  (success, desk unavailable, authentication failure, API failure, refresh
  token rotation) — see [`src/deskbird_automation/notifications.py`](src/deskbird_automation/notifications.py).

## Known limitations / assumptions (please read)

These were deliberate trade-offs so the app never invents an unverified API
endpoint. If you want to tighten them up later, here's exactly what to
capture:

1. **No separate "check availability" or "list my bookings" endpoint is
   used.** No such endpoint was confirmed via a HAR recording, so instead the
   app relies entirely on the response of the single `POST /v1.2/bookings`
   call: Deskbird's own `successfulBookings` list (with a per-booking
   `status`, e.g. `accepted`) is treated as both the availability check and
   the booking confirmation. If you ever see Deskbird reject an
   already-booked desk with a *different* response shape than "booking
   missing from `successfulBookings`" or a 4xx, capture that Network request
   in your browser (open dev tools → Network, try booking a desk you already
   hold) and adjust `_parse_confirmation` / `ACCEPTED_STATUSES` in
   `deskbird_client.py`.
2. **No automatic GitHub Secret rotation.** If Firebase ever returns a new
   `refresh_token` on refresh (rotation behavior for Deskbird's specific
   Firebase project is not confirmed), the app does **not** write it back to
   GitHub automatically, and does **not** email you the new value (a secret
   is never sent by e-mail). It only logs/notifies that rotation happened —
   see "Token rotation" below for the recovery procedure.
3. **Exact 00:01 execution is not guaranteed.** GitHub Actions `schedule`
   triggers run in UTC and can be delayed (GitHub's own documentation warns
   runs may be delayed, especially under load). Each workflow registers
   *two* cron triggers (one for CET, one for CEST) so one of them always
   lines up with 00:01 Europe/Amsterdam; the app itself checks the current
   local weekday at runtime and skips the "wrong" trigger for the current
   season (`enforce_local_weekday` in `booking_service.py`). A very large
   delay that pushes a run past local midnight into the next calendar day
   would cause that week's scheduled run to be skipped — use
   `workflow_dispatch` to catch up manually if that ever happens.
4. **State-file based duplicate prevention**, not a Deskbird API check (see
   point 1). This protects against accidental re-runs (e.g. re-triggering
   `workflow_dispatch`, or both DST cron triggers landing on the same local
   date in summer) but not against someone else also holding/cancelling the
   booking outside this app.
5. **No extra auth headers, cookies or session data are sent.** Only the
   single `Authorization: Bearer <id_token>` header observed in the HAR
   recording is used for Deskbird calls. If a booking call ever fails with an
   authentication-shaped error even though the ID token is fresh, Deskbird
   may require something additional that wasn't present in the captured
   session — capture a fresh HAR and compare its request headers to confirm.

## Project structure

```text
deskbird-automation/
├── src/deskbird_automation/
│   ├── auth.py              # Firebase refresh-token exchange
│   ├── deskbird_client.py   # POST /v1.2/bookings client
│   ├── booking_service.py   # Orchestration: guard, auth, booking, retries, state, notifications
│   ├── scheduler.py         # Booking rules + Europe/Amsterdam date/time math
│   ├── notifications.py     # SMTP email notifications
│   ├── state.py             # Local idempotency state file
│   ├── config.py            # Environment-based configuration
│   ├── main.py              # CLI entrypoint (scheduled booking runs)
│   └── setup_auth.py        # one-time, local, interactive onboarding (see below)
├── tests/                   # pytest test suite (mocks all network calls)
├── .github/workflows/
│   ├── tuesday-booking.yml
│   └── friday-booking.yml
├── state/bookings.json      # created/updated automatically; committed by the workflows
├── Dockerfile                # optional, for local/manual runs only
├── requirements.txt
├── requirements-dev.txt
├── requirements-setup.txt    # Playwright, only for setup_auth.py — never installed in CI
└── .env.example
```

## Local development

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
# edit .env with your own values
pytest -q
python -m deskbird_automation.main --rule tuesday --ignore-weekday-guard
```

With no `.env` changes, `DRY_RUN=true` by default, so nothing is actually
booked — authentication and the booking request are still attempted (if
`FIREBASE_API_KEY` / `DESKBIRD_FIREBASE_REFRESH_TOKEN` are set) only when you
set `DRY_RUN=false`; with `DRY_RUN=true` the app logs what it *would* book
and exits.

## One-time authentication setup (recommended)

Deskbird's sign-in page offers "Continue with Microsoft", "Continue with
Google", or a business-email option. For a Microsoft-Entra-ID-backed
organization, this goes through a real OAuth2 + PKCE login against
`login.microsoftonline.com`, brokered by Deskbird's own backend — there is
no scriptable, browser-free login. `setup_auth.py` does not try to automate
that login; it opens a real local browser, lets *you* sign in exactly as you
normally would (including any MFA prompt), and only watches network traffic
for the Firebase token-refresh call this automation already trusts
(`securetoken.googleapis.com/v1/token`) to capture `FIREBASE_API_KEY` and
`DESKBIRD_FIREBASE_REFRESH_TOKEN` automatically.

```powershell
pip install -r requirements-setup.txt
playwright install chromium
python -m deskbird_automation.setup_auth
```

What happens:

1. A visible, disposable browser window opens to Deskbird's sign-in page.
2. You log in yourself. The script never reads your password, MFA code, or
   any other credential — it only watches for the one confirmed network
   call above. If nothing is captured shortly after you reach your
   dashboard, try reloading the Deskbird page once.
3. The captured refresh token is validated immediately via the existing
   `FirebaseAuthClient.refresh()` — the same code path the scheduled
   workflows use.
4. If the GitHub CLI (`gh`) is installed and authenticated, the script asks
   you, per secret, whether to create/overwrite `FIREBASE_API_KEY` and
   `DESKBIRD_FIREBASE_REFRESH_TOKEN` as GitHub Actions secrets, and sends
   the value to `gh secret set` via stdin (never as a command-line
   argument, never echoed back to you).
5. Without `gh` available/authenticated, each value is copied to your
   clipboard (never printed to the terminal) with instructions to paste it
   into GitHub's web UI yourself; the clipboard is cleared once you confirm.

Security properties: no password/MFA is requested or read; the browser
context is in-memory only (no profile, cookies, storage, HAR file, or
screenshot is ever written to disk) and is always closed, even on error; the
captured values are never printed, logged, or passed as a CLI argument. The
`--har` import path below shares these same properties for the values it
reads.

### Alternative: import from an existing HAR file

If you already have a HAR export that contains a successful Firebase
token-refresh call, you can skip the interactive browser login entirely:

```powershell
python -m deskbird_automation.setup_auth --har "C:\path\to\capture.har"
```

This does **not** require Playwright — the `--har` path never imports it, so
it also works in environments where `requirements-setup.txt` was never
installed.

The parser looks for exactly one thing: a `POST` to
`https://securetoken.googleapis.com/v1/token` with HTTP status `200` and a
`grant_type=refresh_token` request body, and reads `FIREBASE_API_KEY`
(the `key` query parameter), `DESKBIRD_FIREBASE_REFRESH_TOKEN`
(`refresh_token`) and the Firebase user id (`user_id`) all from that one
response. Anything else in the HAR — a failed refresh attempt, the initial
sign-in exchange (`signInWithCustomToken`/`accounts:lookup`), or any other
call — is ignored; nothing is ever combined across two different
request/response pairs.

If your HAR only contains the initial sign-in (no refresh call yet — this
happens if you capture right after logging in), reload the Deskbird tab
after your session has been open a while, or leave it open until Firebase
refreshes the ID token on its own, then re-export the HAR with the refresh
call included.

Once a token is found, it goes through the exact same validation and GitHub
Secrets flow as the interactive path above. The HAR file itself is only ever
opened for reading: it is never copied into the repository, never written
to, and never deleted. **Never commit a HAR file** — it contains live
credentials (`.har` is already excluded via `.gitignore`).

### Token rotation

If Firebase ever issues a new refresh token during a scheduled run, the app
detects this but never e-mails or logs the value. You'll get a notification
to update the secret; do so by re-running `setup_auth.py` (it captures and
offers to store a fresh token pair the same way as initial onboarding) —
or, without `gh`, update `DESKBIRD_FIREBASE_REFRESH_TOKEN` by hand via
GitHub's web UI using a freshly captured value.

## GitHub Secrets

Set these under *Settings → Secrets and variables → Actions* on the repository
(or let `setup_auth.py` set the first two for you — see above):

| Secret | Required | Description |
|---|---|---|
| `FIREBASE_API_KEY` | yes | Firebase Web API key |
| `DESKBIRD_FIREBASE_REFRESH_TOKEN` | yes | Your Firebase refresh token |
| `SMTP_HOST` | optional | SMTP server hostname |
| `SMTP_PORT` | optional | SMTP port (default `587`, STARTTLS) |
| `SMTP_USERNAME` | optional | SMTP username |
| `SMTP_PASSWORD` | optional | SMTP password |
| `SMTP_FROM` | optional | Sender address |
| `SMTP_TO` | optional | Recipient address (your own mailbox) |

Without the SMTP secrets, the app still runs and books desks — it only logs
a warning that no email will be sent.

The workflows need `permissions: contents: write` (already set in the
workflow files) so the default `GITHUB_TOKEN` can commit `state/bookings.json`
back to the repository. If this repository has branch protection on `main`
that blocks the `github-actions[bot]` user from pushing directly, either
allow that actor in your branch protection rules, or adjust the "Commit
updated booking state" step to push to a different, unprotected branch.

## Manual execution

*Actions* tab → select *Tuesday desk booking* or *Friday desk booking* →
*Run workflow*. The `dry_run` input defaults to `true` for manual runs, so
you can safely test the whole pipeline (auth + booking request + email)
without risking a real reservation; set it to `false` to actually book.
Manual runs also ignore the local-weekday guard, so you can run either
workflow on any day of the week to test or to catch up a missed run.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Email: "authenticatie mislukt" | Refresh token expired/revoked | Run `python -m deskbird_automation.setup_auth` again to capture and store a fresh refresh token |
| Email: "NIET beschikbaar" | Desk already booked by you or someone else for that date | Expected behavior — the app will not try another desk. Book manually if needed |
| Email: "API-storing" | Deskbird API or network issue after retries | Check [Deskbird's status](https://api.deskbird.com) manually; re-run via `workflow_dispatch` once resolved |
| Email: "refresh token is vernieuwd" | Firebase returned a new refresh token on this run (value never e-mailed) | Run `python -m deskbird_automation.setup_auth` again to capture and store the current valid token pair |
| Workflow didn't run at all | Scheduled workflows are automatically disabled by GitHub after 60 days of repository inactivity | The weekly state-file commits should prevent this; if it still happens, re-enable the workflow under the *Actions* tab and push a commit |
| Workflow ran but neither desk got booked | Local-weekday guard skipped both DST triggers this week due to a large scheduling delay | Run manually via `workflow_dispatch` with `dry_run=false` |

## Tests

```powershell
pip install -r requirements-dev.txt
pytest -q
```

All external calls (Firebase, Deskbird, SMTP) are mocked; tests never hit a
real API or send real email.

## First safe deployment checklist

1. [ ] Run `python -m deskbird_automation.setup_auth` to obtain
       `FIREBASE_API_KEY` and `DESKBIRD_FIREBASE_REFRESH_TOKEN` (see
       "One-time authentication setup" above), confirming each secret when
       prompted.
2. [ ] If the script fell back to manual instructions, finish setting both
       secrets yourself. Optionally add the `SMTP_*` secrets too.
3. [ ] Confirm the `zoneItemId` values in `scheduler.py` match the desks you
       actually want (`1090573` / `1090577` by default).
4. [ ] Push this repository to GitHub (private repo recommended, since
       `state/bookings.json` and workflow logs could otherwise be visible to
       anyone).
5. [ ] Run *Tuesday desk booking* manually via `workflow_dispatch` with
       `dry_run=true` (the default) and check the Action log: authentication
       should succeed and the log should show what it *would* book.
6. [ ] Run it again with `dry_run=false` once, outside your normal Tuesday
       schedule, to confirm the real booking call also works end-to-end and
       that you receive the success email.
7. [ ] Repeat steps 5–6 for *Friday desk booking*.
8. [ ] Confirm `state/bookings.json` was committed back to the repository
       after the real test booking in step 6.
9. [ ] Leave the scheduled triggers enabled and check your mailbox after the
       next real Tuesday/Friday run.
