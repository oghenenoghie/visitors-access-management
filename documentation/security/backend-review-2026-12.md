# Backend security review — December 2026

Review of the Django REST backend at `main` (`e69b5d2`), run on 29 Dec 2026. Part of M9.

## Method

Read every endpoint's permission classes, queryset scoping and service logic against `permission-matrix.md`, `CLAUDE.md` and the master skill. Every suspected issue was reproduced with a failing test on `main` before it was changed, and each fix has a regression test that fails without it. No finding below is theoretical unless it says so.

Areas covered: authentication, 2FA and recovery, estate and role isolation on every viewset and action, the access engine (verify, check-in, check-out, override, cancellation, suspension), identity documents, throttling and lockouts, settings and secrets, and dependency vulnerabilities (`pip-audit` on `requirements/base.txt`: none known).

## Result at a glance

| ID | Finding | Severity | Status |
|---|---|---|---|
| SR-01 | Django admin site accepts a platform admin's password alone: no 2FA, no lockout | **High** | **Open, needs your decision (D1)** |
| SR-02 | An estate admin could take over an admin of another estate who also belongs to theirs | High (multi-estate) | Fixed in PR #40 |
| SR-03 | Blank `CREDENTIAL_PEPPER` (the `.env.example` default) and missing `REDIS_URL` were accepted in production | High | Fixed in PR #44 |
| SR-04 | Gate scan throttle shared a counter with all other API traffic: normal app use caused 429 at the gate | Medium-high (availability) | Fixed in PR #45 |
| SR-05 | Admin role in one estate gave approve/reject/suspend rights over residents of an estate where the user was only a manager | Medium (multi-estate) | Fixed in PR #39 |
| SR-06 | 2FA guessing limited per address only, so many addresses meant unlimited guesses | Medium | Fixed in PR #41 |
| SR-07 | Successful gate verifications were not recorded (rule: record every attempt) | Low-medium | Fixed in PR #43 |
| SR-08 | Manual override wrote `active` over a `revoked` credential | Low (not exploitable today) | Fixed in PR #42 |

"Fixed in PR" means the PR is open with CI to be confirmed, not merged. SR-02 and SR-05 only matter once a user holds roles in two estates (open question Q4) but are estate-isolation breaks when that happens.

## Needs your decision

**D1. Django admin site (SR-01).** `config/urls.py` mounts the stock `/admin/`. Reproduced: 12 wrong passwords all return 200 with no lockout, then the correct password returns 302 and full access, including the user list, with no TOTP step. The 2FA rule in the architecture is enforced only in the API login flow, so the most powerful accounts can skip it. Nothing is deployed yet (Q8), so nothing is exposed today.

It cannot simply be switched off, because there is **no gate-device API**: registering a `GateDevice` is only possible in this admin site. Options:

- **A (recommended).** Mount `/admin/` only when `ADMIN_ENABLED=true` (default off outside debug), add a small estate-scoped gate-device create/list/deactivate endpoint and dashboard screen so daily work never needs the admin site. Most secure and also the smallest ongoing surface. Roughly one PR for the endpoint and one for the dashboard screen.
- **B.** Keep the admin site but replace its login with the existing password + TOTP + lockout flow. Keeps a powerful tool, but builds a second login path to maintain.
- **C.** Leave it and restrict `/admin/` by network (VPN or IP allow-list) at the proxy in M10. No code, but the control is outside the repo and easy to lose.

**D2. Password sign-in lockout is per (email, address).** Guessing one account's password from many addresses is limited only by the per-address throttle (10/min). Locking the account across all addresses would let anyone who knows an admin's email lock that admin out, and there is no email/SMS or CAPTCHA to recover. Options: leave as is (2FA protects admin accounts anyway, residents are a lower-value target), add a higher cross-address ceiling that triggers a longer per-address delay instead of a lock, or require 2FA for more roles. I recommend leaving it for now; the 2FA cap in SR-06 covers the high-value accounts.

**D3. Overrides on cancelled passes.** A supervisor override with a written reason can admit a visitor whose pass was cancelled, including one cancelled because the resident was suspended. It is audited. Decide whether suspension should be absolute (override refuses) or whether a supervisor may still admit.

**D4. Shift and device binding.** The architecture document says security logins are bound to an active `SecurityShift` and a registered device. The code checks only that the officer has an active role in the gate's estate, so any officer can use any active gate device id of that estate, and there is no `SecurityShift` model. Either build it (and decide how strict) or amend the document.

## Findings in detail

**SR-02 — cross-estate takeover through admin resets.** `administrable_users()` matched any user with a membership in an estate the actor administers. Admin A could issue a reset code for admin B (reproduced, 201), reset B's 2FA, enrol their own authenticator and sign in as B. Fix: an estate admin may administer only users whose memberships all sit inside estates they administer, whatever the membership status. Platform admins handle shared users. Behaviour change: an estate admin can no longer reset someone who also belongs to another estate (for example an officer at two estates).

**SR-03 — unsafe production defaults.** `django-environ` returns `''` for a variable that is set but empty, so the blank `CREDENTIAL_PEPPER=` in `.env.example` became an empty HMAC key. The stored hashes of QR tokens and manual-entry codes then use a publicly known key, and with a copy of the database all 10⁸ possible 8-digit codes can be recomputed in seconds; reset and recovery code hashes share the key. Separately, no `REDIS_URL` silently fell back to per-process memory, so every lockout and throttle is multiplied by the 3 gunicorn workers and resets on restart. Fix: an empty pepper counts as unset, and when `DJANGO_DEBUG` is off the process refuses to start (gunicorn, Celery and `manage.py` alike) unless the Django secret key, pepper, Fernet key and `REDIS_URL` are all safe; the error lists every problem. Also repaired a broken tail in `.env.example`. **Set the pepper before any real data exists and never change it afterwards.**

**SR-04 — gate throttle starved by normal traffic.** `GateAttemptThrottle` inherited the `user` scope, so DRF kept one request history per account for it and for the general per-user throttle. After 30 ordinary calls from an officer's app the next visitor scan returned 429, and the gate fails closed. Fix: its own `gate_attempt` scope (same 30/min). Verify and check-in still share that budget, so one visitor costs two requests, 15 visitors a minute per officer.

**SR-05 — role checked in the wrong estate.** `CanManageResidents` asked "admin of any estate?" while the queryset also exposed residents of estates where the user is a manager. Fix: object-level check against the resident's own estate. Managers still read, and now get 403 on the three actions.

**SR-06 — 2FA guessing.** The failure counter was keyed by (user, address). 40 wrong codes from 40 addresses all returned 401. Fix: a per-account ceiling of 10 wrong codes per lockout window (`TWO_FACTOR["ACCOUNT_MAX_FAILURES"]`), on sign-in and enrolment, not cleared by a successful code. Only someone who already knows the password can reach this step, so a stranger cannot use it to lock an account.

**SR-07 — successful verifications unrecorded.** Fix: an `access.verification_succeeded` audit entry. Audit only: no `AccessEvent`, because a scan is not a movement, and no consumption, which still happens on committed admission.

**SR-08 — override un-revoking a credential.** Not exploitable today because every revocation also cancels the invitation, so scans still read `REVOKED`; fixed because the state was wrong and one change away from letting a revoked QR through.

## Observations, no change made

- **Reset code can be burned by a stranger.** Anyone who knows an email can submit 5 wrong codes and burn the admin-issued code (it is single-use with a 5-attempt limit by design). They are limited by the per-address lockout, and the admin can issue another. Accepted.
- **Manual-entry code space.** 8 digits (your decision) is 10⁸ values. With the 30/min per-officer throttle an account can make about 43,000 guesses a day; the chance that one hits some active pass in the estate is roughly (active passes ÷ 10⁸) per guess. Acceptable at estate scale because only officers can try, every attempt is audited, and the lookup is restricted to the gate's estate. Worth a rejected-attempt alert in M8/M10 (for example, 20 invalid codes in 5 minutes on one gate).
- **Document storage location.** Identity documents are encrypted per file (Fernet data key wrapped by `FIELD_ENCRYPTION_KEY`), type-checked by signature, size-limited, integrity-checked on read and every download is audited. But `default_storage` is the local filesystem relative to the working directory (`private/…`), which is lost on a container redeploy. This is Q8 and an M10 blocker before real documents are collected. The tests also write into `backend/private/`; that path is now ignored by git.
- **Latent lock-ordering detail.** `check_in` evaluates validity on the invitation snapshot loaded with the credential, not the row it locks afterwards. No current path can make that wrong (every status change that matters also touches the credential, which is locked first) but it is cheap to use the locked row. Not changed to keep the review to proven defects.

## Checked and found sound

- JWT: 15-minute access tokens, 7-day rotating refresh tokens with blacklist; refresh revoked on password reset, 2FA reset and logout; deactivated users rejected.
- TOTP: replay prevented by the last used time step under a row lock; secrets encrypted at rest; recovery codes single-use and hashed.
- Reset codes: 60 bits, 30-minute expiry, hashed, constant-time compare, burned after 5 wrong attempts, all sessions revoked on use, issue and redeem audited.
- Login: uniform error for unknown user, wrong password and inactive account; dummy hash equalises timing; lockout response does not reveal whether the account exists.
- Estate isolation: properties, units, assignments, bulk import, audit logs, notifications, invitations, gate activity and documents are all scoped to the right estate with the right role, and answer 404 for out-of-scope objects (the one exception is SR-05).
- Access engine: credentials stored only as keyed hashes; verify never consumes; check-in locks credential then invitation, so concurrent admissions and a concurrent cancellation or suspension are serialised (covered by the existing concurrency test); lock order is consistent across check-in, cancel, override and suspension.
- Suspension revokes credentials and cancels active invitations in the same transaction, as decided.
- Dependencies: no known vulnerabilities in `requirements/base.txt`.

## Not covered

The Next.js dashboard and its BFF (reviewed separately in M9A–M9E), the Flutter apps, the infrastructure and deployment (M10), the Django admin configuration beyond SR-01, FCM delivery against a real project, load testing, and any manual penetration test. A review of the dashboard's dependencies (`pnpm audit`) was not run.

## Verification

Each fix was run through the CI sequence locally (ruff check and format, `manage.py check`, `makemigrations --check`, `spectacular --validate --fail-on-warn`, pytest). The baseline on `main` was 147 passing tests; each fix branch adds its own and passes. The suite as a whole was not run with all seven fixes combined, so CI on the merge to `main` is the final check.
