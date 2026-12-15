# AWS Marketplace AMI: optional email, first-boot secrets, AMI pipeline

Plan to sell DocRouter on AWS Marketplace as an **EC2 AMI** that runs the existing Docker Compose
stack on a single instance, without disturbing any other way DocRouter is installed (local dev,
`tools/run-doc-router-docker.sh`, Docker Hub / GHCR images, Helm, on-prem).

**New directory:** `deploy/ami/` (everything AMI-specific lives here).
**Code changes outside it:** Phase 0 (security fixes, all installs) and Phase 1 (optional email,
password change for the bootstrap admin, opt-in). All of them also benefit on-prem installs.

**Implementation order:** **Phase 0 (security fixes — first, blocks everything else)** →
Phase 0b (dependency vulnerabilities, before the first AMI build) → Phase 1
(email optional + bootstrap admin password change) → **Phase 1c (MongoDB Community Server +
Community Search instead of `mongodb-atlas-local`; blocks the AMI)** → Phase 2 (first-boot secrets, HTTPS, compose
overlay, upgrade/backup scripts) → Phase 3 (Packer pipeline) → Phase 4 (test + Marketplace
submission) →
Later: Phase 5 (AMI + CloudFormation with Textract / Bedrock role), Phase 6 (container / Helm listing).

**Related docs:**

- [Docker setup](./INSTALL.docker.md), [docrouter_docker](./docrouter_docker.md)
- [Environment variables](./env.md)
- [On-prem installation architecture](./on_prem_installation_architecture.md)
- [Simple license](./simple_license.md) — not needed for the Marketplace channel (AWS handles entitlement and billing)

---

## Phase 0: security fixes (do first)

An AMI puts DocRouter on the public internet with a well-known username (`admin`), run by buyers
we never hear from. The gaps below exist in **every install today**, but the AMI makes them much
easier to exploit, and Phase 1b (bootstrap password change) is only meaningful once S1, S2 and S4 are
fixed. Fix them before any AMI work.

**Status (2026-12-06): implemented on branch `security/phase0`, with tests** (Python:
`tests/test_session_security.py`, `test_net_guard.py`, `test_login_security.py`,
`test_api_token_controls.py`; SDK: `tests/unit/http-client-csrf.test.ts`). Differences from the
text below: S8 locks a key out until its oldest counted failure leaves the 15-minute window (no
doubling); the CSRF `Origin` check accepts any of `frontend_origins()` (site URL,
`CORS_ORIGINS_EXTRA`, dev origins); `/auth/complete` no longer accepts `?token=` (it allowed
signing a visitor into another account); sign-in no longer reveals which emails exist (same
message and bcrypt cost; the unverified-email message only after the password matched).

Most of these were already fixed in the `../doc-orchestrator` port. **Reuse its designs and code**
(its `app/session.py`, `app/auth.py`, `app/routes/users.py`, `analytiq_data/net_guard.py`, and
`docs/design/porting.md` §5.2) rather than inventing new ones, so the two code bases stay alike.

### Findings (verified in code)

| # | Severity | Gap | Where (doc-router) | Impact | doc-orchestrator |
|---|---|---|---|---|---|
| S1 | High | **Session JWT never expires** — no `exp` / `iat`; the cookie `max_age` (30 days) only limits the browser | `app/session_jwt.py::mint_session_jwt`, `app/auth.py::user_from_session_jwt` | A leaked token (log, proxy, stolen laptop) is valid forever | Fixed |
| S2 | High | **Sessions cannot be revoked** — password change and admin reset leave existing tokens valid (only deleting the user works) | `app/routes/users.py`, `app/auth.py` | "Change your password" does not evict an attacker; the AMI's forced change is ineffective | Fixed |
| S3 | High | **Session JWT exposed to JavaScript** — `GET /v0/account/auth/session` returns a fresh JWT as `apiAccessToken`, kept in React state and sent as a Bearer token; `POST /v0/account/auth/session` turns any valid JWT back into a cookie | `account_auth.py::_app_session_payload_for_user_async`, `AppSessionContext.tsx`, `OrganizationContext.tsx` | Any XSS can steal a long-lived token, defeating the httpOnly cookie | Fixed (SPA never sees a token) |
| S4 | High | **Self password change does not verify the current password** — the modal asks for it, the backend ignores it | `app/routes/users.py::update_user` | Anyone holding a session can take over the account permanently | Fixed |
| S5 | High | **Outbound requests can reach internal addresses (SSRF).** Webhook delivery posts to any URL with **no guard at all**; the flows HTTP node's guard misses carrier-grade NAT / NAT64 / other non-global ranges, is open to DNS rebinding (checks, then httpx resolves again), and skips the check when a name does not resolve | `analytiq_data/webhooks/dispatch.py:411`; `analytiq_data/flows/url_ssrf_guard.py` | An org admin can make the server call `backend:8000`, `mongodb`, other services on the instance's network, or the cloud metadata endpoint | Fixed (`net_guard.GuardedTransport`, flows.md §9.1 R13; webhooks.md §6) |
| S6 | Medium | **No CSRF check** on cookie-authenticated state changes — only `SameSite=Lax` | `app/auth.py` | Cross-site form posts / same-site subdomain attacks against signed-in users | Fixed (Origin + `X-Requested-With`) |
| S7 | Medium | **`Secure` cookie flag trusts `X-Forwarded-Proto`** from the request, which a client can set when no proxy overwrites it | `app/session_jwt.py::_request_is_https` | Cookie may be sent over plain HTTP in some deployments | Fixed (derived from the configured site URL) |
| S8 | Medium | **No login rate limiting or lockout** | `POST /v0/account/auth/login` | Online password guessing against `admin` on an internet-facing instance | Not fixed |
| S9 | Medium | **No backend password policy** — 8-character minimum exists only in the frontend modal | register model, `UserCreate`, `UserUpdate` | Weak passwords via API, admin user creation, or registration | Not fixed (deliberately "not empty") |
| S10 | Medium | **API token controls** — any user can create account-level tokens; org admins cannot revoke members' tokens; expiry enforcement of `lifetime` unverified | `app/routes/token.py`, `app/auth.py` | Long-lived broad credentials with no admin oversight | Fixed (`docs/design/api-tokens.md`) |

### Fixes

**S1 — expiring sessions** (as doc-orchestrator `app/session.py`)

- `mint_session_jwt` adds `iat` and `exp` (`SESSION_TTL_HOURS`, default 168 = 7 days); the cookie
  `max_age` matches. Decode with `options={"require": ["exp"]}`. Keep the existing claim names
  (`userId`, `userName`, `email`).
- Rollout without forced sign-in: a **legacy token** (no `exp`) arriving in the **cookie** is
  accepted and immediately replaced by a fresh cookie with `iat`/`exp`, so active users never
  notice. Legacy tokens are accepted only until a cutoff stored in the database on the first start
  of the new version (`legacy_sessions_until` = first start + `SESSION_TTL_HOURS`); after that they
  get 401, which closes S1 for tokens nobody is using. Legacy tokens are never accepted as Bearer
  tokens, and S2 still applies (no `iat` = issued before any password change).

**S2 — revoke sessions on password change** (as doc-orchestrator `app/auth.py`, `users.py`)

- Users get `password_changed_at`, set on **every** password change (own change and admin reset).
- `user_from_session_jwt` rejects a token whose `iat` is older than `password_changed_at` → 401
  "The password was changed: sign in again".
- The user who changed their own password gets a fresh cookie in the same response, so only their
  current browser stays signed in.
- Later, if wanted: generalize to a `sessions_valid_after` field also set by "Sign out everywhere"
  and by sysadmin demotion.

**S3 — no token in JavaScript** (as doc-orchestrator porting.md §5.2)

- `GET /v0/account/auth/session` returns only the user (id, email, name, sysadmin flag); drop
  `apiAccessToken`.
- The SPA calls the API with the cookie (same origin through nginx `/fastapi`; in development the
  Vite dev server proxies `/fastapi` to the backend so the browser still sees one origin).
  Replace every frontend use of `apiAccessToken` as a Bearer token (`OrganizationContext.tsx` and
  any others found by search).
- Remove `POST /v0/account/auth/session` once its callers are gone (OAuth callbacks already set the
  cookie in the redirect) — verify with a search first.
- Bearer tokens remain for SDK / MCP / API clients (API tokens, unchanged).

**S4 — verify the current password** (as doc-orchestrator `users.py`)

- `UserUpdate` gains `current_password`. A self-service password change (sysadmins included)
  requires it and checks it with `bcrypt.checkpw` → 400 "The current password is wrong".
- Exempt: users with no password yet (OAuth-only accounts setting a first password).
- Admin resetting **another** user's password does not need it (unchanged).
- Frontend: `PasswordUpdateModal` sends the field it already collects.

**S5 — outbound request guard** (port doc-orchestrator `analytiq_data/net_guard.py`)

- Replace `flows/url_ssrf_guard.py` with `net_guard.GuardedTransport`, an httpx transport that,
  on every request and redirect hop, checks the URL scheme, resolves the host and checks **every**
  address against non-global ranges (loopback, private, link-local, CGNAT, NAT64, multicast,
  reserved…), then **connects to the checked address** (pinned; no DNS rebinding). A name that
  does not resolve is refused. A configured proxy's address is checked and pinned too.
- Use it in: the flows HTTP Request node, the flow credential test, and **webhook delivery**.
- Webhook delivery additionally: follows **no redirects**, reads at most 64 KB of the response,
  refuses credentials in the URL (`user:pass@`), and validates the URL when the webhook is saved
  (clear error in the UI). Check whether response bodies are stored or shown; cap or drop them.
- On-prem installs legitimately call internal systems (ERP, webhooks to a private network): add an
  explicit allow-list, e.g. `OUTBOUND_ALLOW_HOSTS` (host names and CIDRs), empty by default. The
  AMI ships with it empty.

**S6 — CSRF check** (as doc-orchestrator `app/auth.py::check_csrf`)

- For cookie-authenticated POST/PUT/PATCH/DELETE: if an `Origin` header is present it must be one
  of `frontend_origins()` (the site URL, `CORS_ORIGINS_EXTRA`, dev origins), and the request must
  carry `X-Requested-With: XMLHttpRequest`. Otherwise 403 with a message that names both origins
  (the usual cause is opening the app at another address than the site URL).
- Requests authenticated with `Authorization: Bearer` / `X-Api-Key` are exempt.
- Frontend: the shared API client always sends `X-Requested-With`.

**S7 — `Secure` cookie from configuration**

- Set `Secure` when the site URL (`PUBLIC_URL`) starts with `https://`, instead of reading
  `X-Forwarded-Proto` from the request. (On the AMI, `PUBLIC_URL` is `https://…`.)

**S8 — login throttling**

- Count failed logins per `(email)` and per `(client IP)` in a Mongo collection with a TTL index
  (works across uvicorn workers and restarts). After 5 failures in 15 minutes, respond 429 with
  `Retry-After`, doubling the delay up to 15 minutes. Success clears the email counter.
- Client IP from `X-Real-IP` set by our nginx only (trusted-proxy setting; don't trust arbitrary
  `X-Forwarded-For`).
- Same error message for unknown user and wrong password (verify current behavior).
- Port the same change to doc-orchestrator afterwards.

**S9 — backend password policy**

- One `validate_password()` helper (min 8 chars; max 72 UTF-8 bytes, since bcrypt silently
  truncates beyond that) used by register, admin create, admin reset, and self change. Frontend
  messages match. Decide whether doc-orchestrator adopts it too.

**S10 — API token controls** (as doc-orchestrator `docs/design/api-tokens.md`)

- Enforce `lifetime` (days, 0 = no expiry): an expired token gets 401 (verify; add if missing).
- Account-level tokens only for sysadmins; org admins can list and revoke members' org tokens;
  sysadmins can revoke any.
- **Implemented now, no backward compatibility.** Existing account-level tokens owned by
  non-sysadmins stop working (401) as soon as the change ships; a migration deletes them, and
  existing tokens past their `lifetime` are deleted too. Note it in the release notes.

### Tasks

1. `app/session_jwt.py`, `app/auth.py`: `iat`/`exp`, `password_changed_at` check, CSRF check,
   `Secure` from the site URL.
2. `app/routes/account_auth.py`: user-only `/session`, remove `POST /session`, login throttling.
3. `app/routes/users.py`: `current_password`, `password_changed_at`, fresh cookie, password policy.
4. `analytiq_data/net_guard.py` (port) replacing `flows/url_ssrf_guard.py`; use it in the HTTP
   node, credential test, and `webhooks/dispatch.py`; webhook URL validation on save;
   `OUTBOUND_ALLOW_HOSTS`.
5. `app/routes/token.py` / `app/auth.py`: token expiry, sysadmin-only account tokens, admin revoke.
6. Frontend: cookie-only API calls (no `apiAccessToken`), `X-Requested-With` on every request,
   Vite dev proxy, send `current_password`, token-revoke UI for org admins.
7. Migrations (existing mechanism): TTL index for the login-attempts collection; delete account
   tokens owned by non-sysadmins and expired tokens (S10). `password_changed_at` needs none
   (missing = never changed).
8. Docs: `docs/env.md` (`SESSION_TTL_HOURS`, `OUTBOUND_ALLOW_HOSTS`), release note about the
   account-token change (no sign-in is forced).
9. Tests (`packages/python/tests/`; port doc-orchestrator's where they exist, e.g.
   `tests/flows/test_flow_http_guard.py`):
   - legacy cookie token (no `exp`) before the cutoff → accepted and replaced by a cookie with
     `exp`; after the cutoff → 401; as Bearer → 401
   - expired token rejected; token older than
     `password_changed_at` rejected; the changer's new cookie works
   - `/session` response contains no token; `POST /session` gone
   - self password change: wrong or missing `current_password` → 400; OAuth-only user can set a
     first password; admin reset of another user still works and revokes that user's sessions
   - cookie POST without `X-Requested-With` or from a foreign `Origin` → 403; Bearer POST
     unaffected
   - guard: private, loopback, link-local, CGNAT, NAT64 and metadata addresses refused for the HTTP
     node and webhooks; DNS rebinding (name resolving public then private) refused; unresolvable
     name refused; webhook redirect not followed; allow-list permits a configured private host
   - 6th failed login → 429 with `Retry-After`; successful login resets
   - short passwords rejected on every endpoint
   - expired API token → 401; non-sysadmin cannot create an account token; a non-sysadmin's
     pre-existing account token → 401 and is removed by the migration; org admin can revoke a
     member's token
   - existing auth / API-token tests still pass

**Done when:** no session lives longer than its TTL, a password change signs out every other
session, no session token is reachable from JavaScript, an attacker with a session cannot change
the password, cookie-authenticated changes need a same-origin request, the server cannot be made to
call internal addresses, and password guessing is throttled.

---

## Phase 0b: dependency vulnerabilities (Dependabot)

**Status (2026-12-06): done on `security/phase0`** except the image scan (step 6). Python: Pillow 13,
certifi, litellm 1.112.2, dnspython, pyasn1, filelock, opentelemetry-api. LiteLLM ≥ 1.100 needs
boto3 ≥ 1.43, which `aioboto3` (latest 15.5.0) cannot use, so **`aioboto3` was replaced by
`aiobotocore` 3.10 directly** (`ServiceSession` in `aws_client.py`). npm: non-breaking `audit fix`
in frontend, sdk, mcp, tests-ui; sdk / mcp / tests-ui have **no runtime alerts** (only Jest-internal
`glob` / `minimatch`, dev-only). **Left:** `i18next` (moderate) and `quill` (low, no fix) are pinned
by `formiojs` 4; they go away with a migration to `@formio/js` 5 (follow-up). The Vertex `LITELLM_MODEL_PATCHES` are still needed with 1.112.

AWS scans published AMIs (and the container images baked into them) for known vulnerabilities and
asks for a fixed AMI by a deadline. Clearing the open Dependabot alerts **before the first
submission** avoids an immediate rescan finding. As of 2026-12-06 the default branch has **97 open
alerts: 6 critical, 42 high, 40 medium, 9 low**.

### Alerts by package (open, 2026-12-06)

| Priority | Ecosystem / manifest | Package (current → fixed) | Alerts | Ships in the AMI? |
|---|---|---|---|---|
| **P1 critical** | pip `packages/python/requirements.txt` | **Pillow 12.3.0 → ≥ 13.0.0** (heap overflows in TIFF/FPX decoding, bundled libopenjp2) | 43 | Yes (backend image) |
| **P1 critical** | pip | **certifi 2026.1.4 → ≥ 2026.10.18** (compromised emSign intermediates) | 1 | Yes |
| **P1 high** | pip | **litellm 1.97.0 → ≥ 1.100.4** (proxy-admin privilege escalation; we do not run the proxy, but the scanner flags the version) | 1 | Yes |
| **P1 high** | pip | dnspython 2.8.0 → ≥ 2.9.2; pyasn1 0.6.4 → ≥ 0.6.5 (CPU/memory DoS) | 6 | Yes |
| **P2 high** | npm `frontend/package-lock.json` | dompurify → ≥ 3.5.0 (sanitizer bypasses: XSS); follow-redirects → ≥ 1.16.2 | 8 | Yes (frontend bundle) |
| **P2 high** | npm `sdk/package-lock.json` | follow-redirects → ≥ 1.16.2 | 1 | Via the frontend bundle |
| **P3 high/medium** | npm `mcp/package-lock.json` | body-parser, zod, hono, @hono/node-server, qs, ip-address, fast-uri, cross-spawn | 15 | No (separate MCP package) |
| **P3 medium** | pip | filelock → ≥ 4.2.1; opentelemetry-api → ≥ 1.45.2 | 3 | Yes |
| **P3 medium** | npm frontend | fast-uri, i18next → ≥ 26.3.4 | 5 | Yes |
| **P4 dev-only** | npm frontend, sdk, mcp, tests-ui | cross-spawn (Windows-only), glob, minimatch, @vitest/mocker | 11 | No |
| **Low, no fix** | npm frontend | quill (XSS via HTML export) | 1 | Yes |

### Steps

1. **Python (P1/P3)** — bump in `packages/python/requirements.txt`: Pillow 13, certifi, litellm,
   dnspython, pyasn1, filelock, opentelemetry-api.
   - **litellm**: go to the current release (1.112.x, not just ≥ 1.100.4). This also brings Gemini 4
     on Vertex and newer model metadata. Re-run `tests/test_llm_new_models.py`: the
     `LITELLM_MODEL_PATCHES` entries and the temperature / adaptive-thinking rules depend on LiteLLM's
     model map, and newer releases may list the patched Vertex names themselves (then drop the
     patches).
   - **Pillow 13** is a major version: check the OCR / image paths (PDF rendering, image upload,
     thumbnails) and the PyMuPDF / pdf2image interplay; run the OCR tests.
2. **Frontend and SDK npm (P2/P3)** — `npm update` / targeted `npm install <pkg>@<fixed>` for
   dompurify, follow-redirects, fast-uri, i18next; transitive-only packages via `overrides` in
   `package.json` when the parent has not released a fix. Rebuild the SDK `dist/`; run frontend
   typecheck, lint, vitest, and the SDK unit tests; click through document views that render
   sanitized HTML (DOMPurify).
3. **MCP server npm (P3)** — same in `packages/typescript/mcp`. Not part of the AMI, so it can follow.
4. **Dev-only (P4)** — refresh lockfiles in frontend, sdk, mcp, tests-ui; no runtime impact.
5. **quill (no fix)** — confirm whether the HTML-export path is reachable from user content; if not,
   dismiss the alert with that reason, otherwise sanitize the exported HTML with DOMPurify.
6. **Verify** — full Python suite, frontend and SDK tests, build the backend and frontend images,
   then scan the images (e.g. `trivy image` or Amazon Inspector on the Packer build instance) so the
   AMI starts clean. Confirm the Dependabot count on `main` drops to the expected residue.

### Keep it clean afterwards

- Dependabot **alerts** only, no Dependabot PRs (decided 2026-12-10): `.github/dependabot.yml`
  (weekly version-update PRs, added 2026-12-06) was removed, and Dependabot security updates stay
  off. Review the alerts before releases and update dependencies deliberately.
- Before each AMI build (Phase 3), require zero open critical/high alerts on runtime dependencies,
  and scan the built images; AWS's rescans then mostly find base-image (Ubuntu) issues, which a
  rebuild picks up.

**Done when:** no open critical or high alert on a runtime dependency that ships in the AMI, the
remaining alerts are dev-only or dismissed with a reason, and the image scan is clean.

---

## Context and constraints

**Releases:**

| Release | Delivery | AWS permissions on the instance |
|---|---|---|
| 1 (this plan, Phases 1–4) | Plain AMI | **None.** Buyers enter their own LLM keys in the UI; OCR via LLM vision, Mistral, or PyMuPDF |
| 2 (Phase 5) | AMI + CloudFormation template | IAM instance role: Textract, Bedrock (Claude), one S3 bucket |

**Why a plain AMI first:** it is the most common Marketplace product type, so listing is fastest and
all Marketplace features (free trial, reviews, hourly pricing) are supported. Less common types
(multi-AMI, AMI + CloudFormation) take longer to list and some lack features — check feature support
before choosing a type. (See [Lessons learned](#lessons-learned-from-an-experienced-marketplace-seller).)

**Marketplace AMI rules that drive this plan:**

- No default or shared passwords and no baked-in secrets — each instance must get its own.
- No SSH keys, shell history, or logs left in the image.
- SSH access for administration must be possible (recommended security group: HTTP/HTTPS + SSH).
- AWS rescans published AMIs for known vulnerabilities and asks for a fixed AMI by a deadline —
  hence an automated, repeatable build (Phase 3).
- The AMI is ingested from the **seller account in `us-east-1`**; Marketplace copies it to the
  regions chosen in the listing.

**What existed when this plan was written (before Phases 0–1c; kept for context — Phase 0 / 1 / 1c
changed sessions, email and MongoDB since):**

- `deploy/compose/docker-compose.embedded.yml` runs frontend, backend, queue-worker, a one-shot
  `migrate`, `mongodb` (`mongodb/mongodb-atlas-local:latest`) and `nginx` (`nginx:alpine`, host
  port 3000 → 80). It falls back to unsafe defaults: `APP_SECRET=default_secret_for_development`,
  `ADMIN_PASSWORD=admin`, `ENV=dev`, and publishes backend `8000` and MongoDB `27018` on the host.
  DocRouter images use `${IMAGE_TAG:-latest}`.
- `app/startup.py::setup_admin` (called from backend startup, `app/main.py`) creates the admin user
  **only if `ADMIN_EMAIL` is not in the database yet**, and returns early when `ADMIN_EMAIL` or
  `ADMIN_PASSWORD` is empty. So `ADMIN_PASSWORD` matters only on the very first start.
- Login accepts any string of ≥ 3 characters as the email (`LoginRequest` in
  `app/routes/account_auth.py`), so `ADMIN_EMAIL=admin` works.
- The session cookie sets `Secure` only when the request is HTTPS, honoring `X-Forwarded-Proto`
  (`app/session_jwt.py`).
- `ENV` selects the MongoDB database name — it must never change after first boot.
- `analytiq_data/aws/aws_client.py` uses static keys when configured, otherwise the boto3 default
  credential chain (incl. EC2 instance profile). LiteLLM does the same for Bedrock. Release 2 needs
  no credential code changes.
- Users can change their own password via `PUT /v0/account/users/{id}` (`PasswordUpdateModal`).
- Email always goes through Amazon SES (`app/email_utils.py::send_email`). See Phase 1.

---

## Lessons learned from an experienced Marketplace seller

Source: [Ask Me Anything: AWS Marketplace Seller](https://www.youtube.com/watch?v=kz5L_Ue_KyU)
(cloudonaut, Andreas Wittig, 33 min). cloudonaut sells three products only through AWS Marketplace:
a SaaS product, an AMI + CloudFormation product (bucketAV), and a multi-AMI product (HyperEnv for
Jenkins). The recording is a few years old; points marked *dated* have likely changed.

| # | Lesson | How this plan applies it |
|---|---|---|
| 1 | Customers value software that **runs in their own account** — the vendor never touches their data. | Self-contained AMI; documents never leave the buyer's account. A strong argument for medical/insurance buyers. |
| 2 | Uncommon product types took **~1 month** of back-and-forth to list; the multi-AMI type turned out to lack **reviews and free trials**, discovered only after listing. | Release 1 is a plain AMI (most common type). Check feature support before adopting AMI + CloudFormation in Phase 5. |
| 3 | Buyers get root/SSH, so code can't really be protected; the **value is ongoing maintenance**. An AMI can check via instance metadata that it is subscribed to the product. | DocRouter is open source anyway — sell packaging, updates, support. In-place upgrade and backup scripts (Phase 2). Optional later: product-code check at startup. |
| 4 | AWS **rescans AMIs for known vulnerabilities** and asks for a fixed AMI by a deadline. | Automated, repeatable Packer build with pinned images (Phase 3); CI on release tags later. |
| 5 | AWS **manually reviews CloudFormation templates** — security groups and IAM policies get questioned. | Least-privilege role in Phase 5; minimal security group. |
| 6 | Sellers **don't get buyer contact details** — only account ID, country, usage. AWS notifies buyers of new versions. | Support email on the in-app welcome screen; clear upgrade instructions (`docrouter-upgrade`). |
| 7 | A two-person company does **email support**, occasionally a video call; investing in **fault-tolerant installs and clear instructions** cut support the most. | First-boot automation with retries, no manual setup steps, clear usage instructions (Phase 4). |
| 8 | Share the AMI once; Marketplace **copies it to the chosen regions**. Test in every region offered. | Release 1: any region. Phase 5: only regions with both Textract and Bedrock Claude. |
| 9 | Marketplace **requires SSH access** on AMIs, conflicting with Security Hub advice to use Session Manager. | Recommended security group includes 22; re-check current AMI policy. |
| 10 | *Dated:* AMI + CloudFormation updates went through **Excel spreadsheets** handled by the Marketplace team. | Expect self-service versions in the Management Portal / Catalog API today; verify. |
| 11 | **Container products** can run on ECS/EKS (even EKS Anywhere on-prem); **Lambda is not sellable**. | Phase 6 (Helm on EKS). |
| 12 | Marketplace handles **billing and worldwide reach**; usage reports arrive daily. Selling to US GovCloud needs a US entity. | Analytiq Hub LLC is a US entity — GovCloud possible later. |
| 13 | Most product ideas fail — **ship a small version, then iterate**. | Release 1 is deliberately minimal (no AWS permissions). |

---

## Phase 1: application changes (email optional, bootstrap admin password change)

### 1a. Make email optional (SES / SMTP / none)

**Status (2026-12-06): implemented on `security/phase0`, with tests** (`tests/test_email_transport.py`,
`frontend/src/components/EmailOptional.spec.tsx`). Differences from the text below: SES is selected
whenever `SES_FROM_EMAIL` is set (no AWS-credential probe, so SES installs behave exactly as
before); the settings API is `GET /v0/account/email/settings`, `PUT`/`DELETE /v0/account/email/smtp`,
`POST /v0/account/email/test`; invitations always return `invitation_url` (plus `email_sent`) to the
admin who created them. **Changing your own email** (so the AMI's `admin` can add a real address):
Profile → Change email, `POST /v0/account/auth/email-change` (current password required, address must
be unused). With email configured the old address stays until the link sent to the new one is opened
(`/auth/confirm-email-change`, `POST .../email-change/confirm`, 24 h, single use); without email the
change applies at once (`tests/test_email_change.py`, `frontend/src/components/EmailChange.spec.tsx`).

#### Problem

`send_email` always uses SES with the app's AWS credentials. On a Marketplace instance (no AWS
permissions) every email path fails:

| Feature | Location | Behavior without SES today |
|---|---|---|
| Self-registration | `POST /v0/account/auth/register` (`app/routes/account_auth.py`) | Returns 500 "Registration failed"; login also requires `email_verified` |
| Resend verification | `app/routes/emails.py` (`send_verification_email`) | Fails |
| Invitations | `POST /v0/account/email/invitations` (`app/routes/emails.py`) | Fails **and deletes the invitation** |
| Admin creates user | `app/routes/users.py` | **Works** — user is created with `email_verified: True` |
| Admin sets a user's password | `app/routes/users.py` (update, `password` field) | **Works** |

There is no forgot-password email flow, so nothing else depends on email.

#### Design

**Transport selection** (resolved at send time, so admin UI changes apply without restart):

| Transport | Selected when | Notes |
|---|---|---|
| `ses` | `SES_FROM_EMAIL` set and AWS credentials available | **Current behavior — unchanged** for hosted SaaS and existing installs |
| `smtp` | SMTP host configured (DB or env) | Microsoft 365, Google Workspace, SendGrid, Mailgun, company relay, or **SES SMTP credentials** (username/password, no IAM) |
| `none` | neither | Marketplace AMI default |

**SMTP settings:** `SMTP_HOST`, `SMTP_PORT` (default `587`), `SMTP_USER`, `SMTP_PASSWORD`,
`SMTP_FROM`, `SMTP_SECURITY=starttls|ssl|none` (default `starttls`). Store them in the
`cloud_config` collection as a new `type: "smtp"` document with the password encrypted via
`ad.crypto.encrypt_secret` (same pattern as `type: "aws"` / `"gcp"` / `"azure"` in
`analytiq_data/cloud/cloud_config.py`).

**Precedence (one rule, no ambiguity):**

1. `EMAIL_TRANSPORT=ses|smtp|none` env var, if set, is a **hard override** of the transport choice
   (ops escape hatch, e.g. force `none`). The Settings → Email page shows a read-only banner
   "Transport forced by EMAIL_TRANSPORT" when it is set.
2. Otherwise, **the DB document wins once it exists.** `SMTP_*` env vars only **seed** the DB
   document when there is none (on first read); after that, edits in the UI are authoritative and
   env changes are ignored (logged once at startup as "SMTP env ignored: settings stored in DB").
3. No DB document and no `SMTP_HOST` → fall back to SES detection, then `none`.

Note: EC2 blocks outbound port 25 by default — default to 587 and say so in the UI help text.

**Behavior with `none`:**

- **Self-registration disabled.** Backend returns 403 with a clear message; frontend hides
  "Don't have an account? Register" on `pages/auth/signin.tsx`.
- **Invitations still work, link-only.** The invitation is created and the response includes
  `invitation_url` so the admin can copy and share it. Do not delete the invitation when there is
  no transport. (When a transport is configured but sending fails, keep today's delete-and-500.)
- **Verification emails skipped** (no-op with a log line).
- **Admin creates users / resets passwords** — already supported.

#### Tasks

1. `analytiq_data/email/` (new) or `app/email_utils.py`:
   - `async def get_email_transport(analytiq_client) -> Literal["ses", "smtp", "none"]`
     implementing the precedence rule above
   - `async def email_enabled(analytiq_client) -> bool`
   - `send_email` dispatches to `_send_ses` (existing code) or `_send_smtp`
     (`smtplib` + `email.message.EmailMessage`, run with `asyncio.to_thread`).
2. `analytiq_data/cloud/cloud_config.py`: `get_smtp_config_dict` / save helpers for `type: "smtp"`,
   including seed-from-env when no document exists.
3. Admin API: `GET/PUT /v0/account/email/smtp` (sysadmin only; never return the password, only
   `has_password`; include `forced_transport` when `EMAIL_TRANSPORT` is set), plus
   `POST /v0/account/email/smtp/test` to send a test email.
4. Public capabilities endpoint (no auth), e.g. `GET /v0/account/auth/capabilities` →
   `{ "email_enabled": bool, "registration_enabled": bool, "google": bool, "github": bool }`.
   Also use it to hide Google/GitHub buttons when their client IDs are not configured
   (verify current behavior on an instance with no OAuth settings).
5. `app/routes/account_auth.py`: `register_with_password` returns 403 when email is disabled.
6. `app/routes/emails.py`: invitation and verification paths per "Behavior with `none`".
   Add `invitation_url` to `InvitationResponse` (returned to admins only).
7. Frontend:
   - `signin.tsx`: hide Register when `registration_enabled` is false.
   - Invitation UI: show a "Copy invite link" control when `invitation_url` is returned.
   - Settings → Email (sysadmin): SMTP form + "Send test email"; forced-transport banner.
   - TypeScript SDK types for the new endpoints/fields.
8. Docs: `docs/env.md` (new variables + precedence rule), `docs/INSTALL.docker.md` (email section).
9. Tests (`packages/python/tests/`):
   - transport selection matrix (ses / smtp / none)
   - precedence: `EMAIL_TRANSPORT` overrides DB; env seeds DB when empty; DB wins over changed env
   - SMTP send with a mocked `smtplib.SMTP`
   - register → 403 when `none`; invitation kept and URL returned when `none`
   - existing SES tests still pass unchanged

**Done when:** a fresh stack with no AWS credentials and no SMTP lets the admin create users,
invite by copied link, and reset passwords; configuring SMTP in the UI enables registration,
verification, and invitation emails; SES installs behave exactly as before.

### 1b. Password change for the bootstrap admin

**Status (2026-12-06): implemented on `security/phase0`, with tests**
(`tests/test_bootstrap_password_change.py`, `frontend/src/vite/ChangePassword.spec.tsx`).

The AMI's initial admin password is the EC2 instance ID, which is visible to anyone in the buyer's
account with `ec2:Describe*`. The admin is asked to replace it at first sign-in. **Depends on
Phase 0** (S2: the change revokes other sessions; S4: it verifies the current password).

**Design (opt-in via env, default off — no change for existing installs):**

- `ADMIN_PASSWORD_CHANGE_REQUIRED=true` → `setup_admin` creates the admin with
  `password_change_required: True`. Existing users are never touched.
- The session (`GET /v0/account/auth/session` → `passwordChangeRequired`) and the login response
  (`password_change_required`) report the flag.
- **The UI asks; the backend does not block.** `RequireAuth` sends every app route to
  `/auth/change-password` while the flag is set: a page that cannot be dismissed (only "Sign out"),
  asking for the initial password and a new one. API calls are not refused with 403: someone who
  knows the instance ID could change the password themselves anyway, so a block adds little.
- **Replacing the bootstrap password revokes the account's API tokens.** The first password change
  of a flagged account (own change, or a sysadmin reset) clears the flag and deletes that user's
  API tokens (account and organization): whoever signed in with the instance ID before the real
  admin could have created one, and tokens outlive the session revocation a password change does.
  Later password changes leave tokens alone.

---

## Phase 1c: MongoDB Community Server + Community Search (replace `mongodb-atlas-local`)

**Why (license, verified 2026-12-06):** the stack runs `mongodb/mongodb-atlas-local`. Its license
files (`/usr/share/licenses/mongodb/` in the image) show three components: `server` (mongod) under
the **SSPL**, `runner` under Apache 2.0, and **`mongot` (full-text and vector search) under a
proprietary MongoDB license** that grants use only *"subject to You having purchased a MongoDB Atlas
subscription"*, *"for testing and development purposes and not for production use cases"*, and
forbids to *"sell, sublicense, rent, lease, distribute, market, or commercialize"* it. An AMI sold on
the Marketplace is all of those, so **`mongodb-atlas-local` cannot ship in the AMI**. The same applies
to customers running `deploy/compose/docker-compose.embedded.yml` in production (on-prem).

**Replacement:** MongoDB **Community Edition with Community Search**: `mongot` for self-managed
Community Edition, under the **SSPL** (same license as the server), no fee, announced GA by MongoDB.
Official images: `mongodb/mongodb-community-server` (mongod) and `mongodb/mongodb-community-search`
(mongot). Supports `$search`, `$searchMeta`, `$vectorSearch` and `createSearchIndex`, which the
knowledge base already uses.

**Requirements (check the current MongoDB compatibility page when starting):**
- MongoDB **8.3+** for self-managed Search (one MongoDB page says 8.2; use ≥ 8.3).
- mongod must run as a **replica set** (mongot syncs from it); a standalone mongod is not supported.
- A dedicated **mongot sync user** (password file) and the mongod `setParameter` entries pointing at
  mongot (gRPC, port 27028 by default).
- **Access control on** (the quick-start in MongoDB's docs is deliberately insecure): keyfile for
  the replica set, app user, sync user; nothing published on the host.

**SSPL note:** section 13 applies to offering MongoDB itself as a service to third parties. Buyers
run DocRouter (which uses MongoDB internally) in their own accounts, and the images ship unmodified
with their license files. That is the usual pattern for products bundling MongoDB, but get a short
confirmation from MongoDB (legal@mongodb.com) or counsel before listing.

**Status (2026-12-06): the embedded compose runs on Community Server + Community Search** (tasks
1, 2, 3 for compose, 5 and 6 done; task 4 is Phase 2 work):
- Images `mongodb/mongodb-community-server:8.3.17-ubi9-slim` and
  `mongodb/mongodb-community-search:1.79.1` (8.3 is the documented minimum; 9.0 support for Search
  is not documented yet). Config and scripts in `deploy/compose/mongodb/`.
- One-member replica set `rs0` with keyfile and access control. Passwords
  (`MONGODB_ROOT_PASSWORD`, `MONGODB_APP_PASSWORD`, `MONGOT_PASSWORD`) live in the env file
  (`generate-env.sh`; the make target keeps them in `.env.compose.embedded`). `mongodb-secrets`
  writes them and a generated keyfile into a volume; `mongodb-init` (the server image's `mongosh`,
  run in mongod's network namespace so the localhost exception applies on a fresh volume) initiates
  the replica set and creates `root`, the app user `docrouter` (`readWriteAnyDatabase` +
  `dbAdminAnyDatabase`, enough to create search indexes) and `mongot` (`searchCoordinator`); both
  re-run on every `up`. The app connects with
  `mongodb://docrouter:…@mongodb:27017/?replicaSet=rs0&authSource=admin`.
- **The full Python suite passes against it as the `docrouter` user** (1870 passed, 2 skipped),
  including the KB tests that create real search indexes.
- **Search index definitions live in mongod** (`__mdb_internal_search.indexCatalog`): deleting the
  mongot volume only costs a rebuild (~40 s for a small index); indexes survive mongod / mongot
  restarts and `down` / `up`. `migrate` now also recreates missing KB search indexes on every run
  (a restored dump carries the schema version but not the search indexes).
- **Upgrade path for atlas-local installs:** `migrate-from-atlas-local.sh` starts a temporary
  atlas-local container on the old volumes, streams `mongodump | mongorestore` into the new database
  and runs `migrate`; tested end to end (data, KB search, backend sign-in). `make
  deploy-compose-embedded` refuses to start an empty database next to an unmigrated old volume
  (`check-legacy-volume.sh`).
- Gotchas found: run `mongod` directly, not the image entrypoint (it re-runs `rs.initiate()` without
  credentials on every start and crash-loops once users exist); the member must be named
  `mongodb:27017`; mongot's default config path is `/mongot-on-prem/config.default.yml`; the mongot
  password file must have no trailing newline; secrets are owned by uid 1000. For the old
  atlas-local volume: same hostname (`mongodb`) and both volumes (`/data/db`, `/data/configdb`) or
  it never becomes primary.
- The slim server image has no `mongodump` / `mongorestore`: Phase 2 backup / restore must install
  MongoDB Database Tools (Apache 2.0) on the host or in a tools image.
- Idle memory after start: mongod ~130 MB, mongot ~360 MB (JVM); measure again with real data on
  the AMI instance size. Limits in compose: mongod 1 GB, mongot 2 GB.
- Still open: local development (`make dev`) and CI keep `atlas-local` (allowed for development and
  testing); consider moving CI to `deploy/compose/mongodb/docker-compose.yml`. SSPL confirmation from
  MongoDB / counsel.

### Tasks

1. **Prototype** a compose with `mongodb-community-server` (≥ 8.3, replica set, keyfile, users) and
   `mongodb-community-search` (sync user, config); health checks so `migrate` / `backend` start only
   when both are ready (search indexes need mongot up).
2. **Knowledge base:** run the KB indexing / search tests (`tests/test_kb_*`, `test_index_reconcile`,
   `kb_search_index_ensure`) against it; compare vector-index creation, `$vectorSearch` results and
   lexical search with `atlas-local`. Fix any API differences in `analytiq_data/kb/`.
3. **Connection string:** `MONGODB_URI` with credentials and `replicaSet` (today
   `mongodb://mongodb:27017/?directConnection=true`, no auth); update compose, Helm values and docs.
4. **AMI:** use it in `docker-compose.ami.yml` (Phase 2) with pinned image tags; first boot generates
   the keyfile and the DB / sync-user passwords into `secrets.env`; `docrouter-backup` /
   `-restore` use `mongodump` / `mongorestore` against the authenticated replica set and recreate
   search indexes after restore.
5. **On-prem / embedded compose:** switch `docker-compose.embedded.yml` too (production installs must
   not run `atlas-local`), with a migration note for existing installs (dump / restore into the new
   containers). Local development may keep `atlas-local` (development and testing are allowed).
6. **Docs:** INSTALL.docker.md, on-prem architecture, env.md (new variables), and the license note.

**Done when:** the AMI and the embedded compose run only SSPL / Apache-licensed MongoDB components,
all knowledge-base tests pass against Community Server + Community Search, and backup / restore /
upgrade work with authentication on.

---

## Phase 2: first-boot secrets, HTTPS, compose overlay, upgrade and backup

**Status (2026-12-07): files in `deploy/ami/` (branch `marketplace/ami`), tested locally.**
`deploy/ami/test/local-test.sh` runs first boot, the stack and post-start on Docker (an Alpine
"host" container with bash / GNU tools / docker CLI, and a fake IMDS) and checks 18 things, all
passing: secrets.env mode 600; ENV=prod even when `override.env` sets ENV; PUBLIC_URL from
`override.env`; three generated MongoDB passwords; self-signed certificate; 80 → 443 redirect;
app and API over HTTPS; backend port not published; sign-in as `admin` with the instance ID;
`Secure` session cookie; forced password change; ADMIN_PASSWORD dropped from `.env` and the backend
container after first start; APP_SECRET stable across boots; and after a reboot the admin still
signs in (data kept) and ADMIN_PASSWORD stays absent. Backup / restore / upgrade need the instance
(host `mongodump`, systemd) and are Phase 4 checks.

Changes from the design below (Phase 1c came later):
- `secrets.env` also holds `MONGODB_ROOT_PASSWORD`, `MONGODB_APP_PASSWORD`, `MONGOT_PASSWORD`
  (hex, generated once; added to secrets files from older versions). `override.env` cannot set them.
- MongoDB keeps the base file's `127.0.0.1:27018` binding (loopback only, authentication on) instead
  of `ports: !reset []`: `docrouter-backup` / `-restore` use the host's `mongodump` / `mongorestore`
  (the slim server image has no tools). The overlay no longer sets the MongoDB image or memory: the
  base file already runs Community Server + Search with pinned tags.
- `post-start.sh` signs in to MongoDB as root (password through the environment, not argv).
- `docrouter-restore` takes ENV / APP_SECRET / ADMIN_EMAIL from the backup but keeps this instance's
  MongoDB passwords (its database users were created with them) and its `ADMIN_PASSWORD` (the
  instance ID: an admin who has not yet changed the bootstrap password gets it at the next start, so
  the sign-in page's "EC2 instance ID" stays true on a fresh instance); restoring excludes `admin.*`,
  `config.*`, `local.*` and `__mdb_internal_search.*` (migrate recreates the search indexes).
- The overlay also requires PUBLIC_URL and removes the `build:` sections; nginx is pinned to
  `nginx:1.30.8-alpine` (stable line).
- `deploy/ami/build-bundle.sh <version>` builds the release bundle (the exact `/opt/docrouter` tree,
  including the base compose file and `mongodb/` config); `test/check-nginx-sync.sh` is the drift
  check for the copied nginx location blocks.

Remaining Phase 2 tasks: attach the bundle in the release workflow (task 3); tasks 4–5 are Phase 4
checks on a real instance.

### Design

No application changes beyond Phase 1. The AMI writes a proper `.env` **before the containers
start**, on every boot, from these sources:

| File | Written | Owner | Contents |
|---|---|---|---|
| `/etc/docrouter/secrets.env` | **Once per instance**, atomically | firstboot | `ENV=prod`, `APP_SECRET` (random), `ADMIN_EMAIL=admin`, `ADMIN_PASSWORD` = EC2 instance ID |
| `/etc/docrouter/tls/{cert,key}.pem` | Once, if missing | firstboot (buyer may replace) | Self-signed certificate |
| `/etc/docrouter/override.env` | Never by us | **Buyer** | Optional: `PUBLIC_URL=https://docs.example.com`, extra env (e.g. LLM keys) |
| `/etc/docrouter/admin-initialized` | Once, after the admin user exists | post-start | Marker: stop passing `ADMIN_PASSWORD` |
| `/opt/docrouter/.env` | **Every boot** | firstboot | secrets + `IMAGE_TAG` + `COMPOSE_PROJECT_NAME` + `PUBLIC_URL` + override |

- `ENV` picks the DB name and `APP_SECRET` is the key `ad.crypto.encrypt_secret` uses for stored
  LLM/cloud/SMTP secrets — neither may ever change. `override.env` may not set them (filtered out).
- `PUBLIC_URL` is recomputed every boot (the public IP changes on stop/start unless an Elastic IP
  is attached) **unless `override.env` sets it** — a buyer's domain / ALB setup survives reboots.
  Fallback order: `public-hostname` → `public-ipv4` → `local-ipv4` (VPCs without DNS hostnames have
  no `public-hostname`).
- `ADMIN_PASSWORD` is passed to the containers only until the admin user exists; afterwards it is
  dropped from `.env` and the container environment (`setup_admin` returns early on an empty value).
- `COMPOSE_PROJECT_NAME=docrouter` keeps Docker volume names stable across upgrades.

**Instance ID as initial password** is a common Marketplace pattern: the buyer sees it in the EC2
console without SSH. Usage instructions: "Open `https://<public DNS>/`, accept the self-signed
certificate warning, sign in as `admin` with your instance ID; you will be asked to set a new
password." Phase 1b asks for the change on every route until it is made.

**HTTPS:** nginx serves 443 with the certificate in `/etc/docrouter/tls/` and redirects 80 → 443.
Self-signed by default (browser warning, but credentials are never sent in cleartext). For a real
certificate, the buyer either replaces `cert.pem`/`key.pem` (and sets `PUBLIC_URL` in
`override.env`), or puts an ALB + ACM in front and sets `PUBLIC_URL` to the ALB's domain. Let's
Encrypt automation is a later improvement.

### Files (`deploy/ami/files/` → `/opt/docrouter/` on the instance)

`firstboot.sh` — runs as `ExecStartPre` on every boot; idempotent; fails the unit (instead of
writing bad state) if instance metadata is unavailable:

```bash
#!/usr/bin/env bash
set -euo pipefail
CONF=/etc/docrouter
SECRETS=$CONF/secrets.env           # once per instance; never rewritten
OVERRIDE=$CONF/override.env         # optional, buyer-owned; never touched
ADMIN_DONE=$CONF/admin-initialized  # set by post-start.sh
TLS=$CONF/tls
APP=/opt/docrouter
ENV_FILE=$APP/.env                  # rebuilt every boot

imds_token() {
  local t
  for _ in $(seq 1 30); do
    if t=$(curl -sf -m 2 -X PUT http://169.254.169.254/latest/api/token \
             -H 'X-aws-ec2-metadata-token-ttl-seconds: 300') && [ -n "$t" ]; then
      echo "$t"; return 0
    fi
    sleep 2
  done
  echo "firstboot: instance metadata unavailable" >&2; return 1
}
TOKEN=$(imds_token)
md() { curl -sf -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
       "http://169.254.169.254/latest/meta-data/$1"; }

install -d -m 700 "$CONF"
umask 077

# 1. Per-instance secrets: validated, written once, atomically (tmp + mv).
if [ ! -s "$SECRETS" ]; then
  IID=$(md instance-id)             # plain assignment: a failure aborts under set -e
  [[ "$IID" =~ ^i-[0-9a-f]{8,17}$ ]] || { echo "firstboot: bad instance id '$IID'" >&2; exit 1; }
  APP_SECRET=$(openssl rand -base64 32)
  [ -n "$APP_SECRET" ]
  tmp=$(mktemp "$CONF/.secrets.XXXXXX")
  printf 'ENV=prod\nAPP_SECRET=%s\nADMIN_EMAIL=admin\nADMIN_PASSWORD=%s\n' \
         "$APP_SECRET" "$IID" > "$tmp"
  sync "$tmp"
  mv "$tmp" "$SECRETS"
  echo "DocRouter: sign in as 'admin' with the EC2 instance ID as password" > /dev/console
fi

# 2. Public address, with fallbacks.
HOST=$(md public-hostname 2>/dev/null || true)
[ -n "$HOST" ] || HOST=$(md public-ipv4 2>/dev/null || true)
[ -n "$HOST" ] || HOST=$(md local-ipv4)

# 3. Self-signed TLS certificate, once (buyer may replace the files).
if [ ! -s "$TLS/cert.pem" ] || [ ! -s "$TLS/key.pem" ]; then
  install -d -m 700 "$TLS"
  if [[ "$HOST" =~ ^[0-9.]+$ ]]; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$HOST" \
    -addext "subjectAltName=$SAN" -keyout "$TLS/key.pem.tmp" -out "$TLS/cert.pem.tmp" 2>/dev/null
  mv "$TLS/key.pem.tmp" "$TLS/key.pem"
  mv "$TLS/cert.pem.tmp" "$TLS/cert.pem"
fi

# 4. Rebuild .env atomically.
tmp=$(mktemp "$APP/.env.XXXXXX")
{
  if [ -f "$ADMIN_DONE" ]; then grep -v '^ADMIN_PASSWORD=' "$SECRETS"; else cat "$SECRETS"; fi
  echo "IMAGE_TAG=$(cat "$APP/IMAGE_TAG")"
  echo "COMPOSE_PROJECT_NAME=docrouter"
  if ! grep -q '^PUBLIC_URL=' "$OVERRIDE" 2>/dev/null; then
    echo "PUBLIC_URL=https://$HOST"
  fi
  if [ -f "$OVERRIDE" ]; then
    grep -vE '^(ENV|APP_SECRET|ADMIN_EMAIL|ADMIN_PASSWORD|IMAGE_TAG|COMPOSE_PROJECT_NAME)=' "$OVERRIDE" || true
  fi
} > "$tmp"
mv "$tmp" "$ENV_FILE"
```

`post-start.sh` — runs as `ExecStartPost` (failure does not fail the unit); once the admin user
exists, writes the marker so `ADMIN_PASSWORD` is dropped from the next `.env`, then recreates the
app containers so it also leaves their environment:

```bash
#!/usr/bin/env bash
set -euo pipefail
CONF=/etc/docrouter
[ -f "$CONF/admin-initialized" ] && exit 0
cd /opt/docrouter
F=(-f docker-compose.embedded.yml -f docker-compose.ami.yml --env-file .env)
for _ in $(seq 1 60); do        # up to ~10 min for first start
  n=$(docker compose "${F[@]}" exec -T mongodb mongosh --quiet --eval \
        'db.getSiblingDB("prod").users.countDocuments({email:"admin"})' 2>/dev/null || echo 0)
  if [ "${n//[^0-9]/}" -ge 1 ] 2>/dev/null; then
    touch "$CONF/admin-initialized"
    /opt/docrouter/firstboot.sh                       # rebuild .env without ADMIN_PASSWORD
    docker compose "${F[@]}" up -d --pull never backend queue-worker migrate
    exit 0
  fi
  sleep 10
done
echo "post-start: admin user not found yet; will retry next boot" >&2
```

`docker-compose.ami.yml` — overlay on the unchanged `docker-compose.embedded.yml`. Requires
Compose ≥ 2.24.4 for `!reset` / `!override` (Phase 3 installs Compose from Docker's apt repo and
checks the version). The `:?` forms make the stack refuse to start without first-boot values
instead of falling back to the unsafe defaults:

```yaml
x-app-env: &app-env
  ENV: ${ENV:?ENV missing - run firstboot.sh}
  APP_SECRET: ${APP_SECRET:?APP_SECRET missing - run firstboot.sh}
  ADMIN_PASSWORD: ${ADMIN_PASSWORD:-}          # empty after first start; never "admin"
  ADMIN_PASSWORD_CHANGE_REQUIRED: "true"       # Phase 1b

services:
  nginx:
    image: nginx:<pinned version>-alpine       # never a floating tag in an AMI
    ports: !override
      - "80:80"
      - "443:443"
    volumes: !override
      - ./nginx.ami.conf:/etc/nginx/conf.d/default.conf:ro
      - /etc/docrouter/tls:/etc/nginx/tls:ro
  backend:
    ports: !reset []      # API reachable only through nginx
    environment: *app-env
  queue-worker:
    environment: *app-env
  migrate:
    environment: *app-env
  mongodb:
    # Phase 1c: Community Server + a separate mongot (Community Search) service, both SSPL;
    # never mongodb-atlas-local (its mongot is licensed for development/testing only).
    image: mongodb/mongodb-community-server:<pinned ≥ 8.3>   # never :latest in an AMI
    ports: !reset []      # never expose the database
    deploy:
      resources:
        limits:
          memory: 2G      # base is 1G; mongot needs headroom once vector search is used
```

`nginx.ami.conf` — 80 → 443 redirect, TLS on 443, and the same two `location` blocks as
`deploy/compose/nginx.conf` with `X-Forwarded-Proto https` (so the backend marks the session cookie
`Secure`). The location blocks are a **copy**; a Phase 4 check diffs them against the base file so
they stay in sync:

```nginx
server {
    listen 80;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;
    ssl_certificate     /etc/nginx/tls/cert.pem;
    ssl_certificate_key /etc/nginx/tls/key.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;

    # --- keep in sync with deploy/compose/nginx.conf (X-Forwarded-Proto fixed to https) ---
    location /fastapi/ { ... proxy_pass http://backend:8000/; proxy_set_header X-Forwarded-Proto https; ... }
    location /         { ... proxy_pass http://frontend:80/;  proxy_set_header X-Forwarded-Proto https; ... }
}
```

`docrouter.service` — systemd unit. `--pull never`: the instance runs exactly the images baked
into the AMI (or installed by `docrouter-upgrade`), and boots without internet access:

```ini
[Unit]
Description=DocRouter
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/docrouter
TimeoutStartSec=15min
ExecStartPre=/opt/docrouter/firstboot.sh
ExecStart=/usr/bin/docker compose -f docker-compose.embedded.yml -f docker-compose.ami.yml --env-file .env up -d --pull never
ExecStartPost=-/opt/docrouter/post-start.sh
ExecStop=/usr/bin/docker compose -f docker-compose.embedded.yml -f docker-compose.ami.yml --env-file .env down

[Install]
WantedBy=multi-user.target
```

### Upgrades, backups, and data

MongoDB data lives in the `docrouter_doc-router-local-mongodb` Docker volume on the root EBS volume.
A new AMI version means a new instance, so **the primary upgrade path is in place**; moving to a
new instance goes through backup/restore. A backup must include `secrets.env`: without the same
`APP_SECRET`, stored LLM/cloud/SMTP keys cannot be decrypted, and without the same `ENV` the app
looks in a different database.

**Release bundle:** every release publishes `docrouter-ami-bundle-<version>.tar.gz` (+ `.sha256`)
on the GitHub release — the contents of `deploy/ami/files/`, the base compose file, and
`IMAGE_TAG`. The Packer build and `docrouter-upgrade` both consume it, so the AMI and in-place
upgrades install identical files.

Scripts (in `deploy/ami/files/`, symlinked into `/usr/local/bin/` by `install.sh`):

| Script | What it does |
|---|---|
| `docrouter-backup [dest]` | `mongodump --archive --gzip` via the `mongodb` container + `secrets.env`, `override.env`, `tls/`, `IMAGE_TAG` → `dest/docrouter-<UTC timestamp>.tar` (mode 600; default `/var/backups/docrouter`). Prints the path. |
| `docrouter-upgrade <version>` | Download bundle + verify SHA-256 → `docrouter-backup` → `docker compose pull` the new images (with `IMAGE_TAG=<version>` and the existing `.env`) → `systemctl stop docrouter` → install new files into `/opt/docrouter` → write `IMAGE_TAG` → `systemctl start docrouter` (the `migrate` job runs schema migrations). Nothing is stopped until the download and pull succeed. |
| `docrouter-restore <backup.tar>` | `systemctl stop docrouter` → restore `secrets.env` / `override.env` / `tls/`, remove `admin-initialized` (post-start sets it again) → `firstboot.sh` → start only `mongodb`, wait healthy → `mongorestore --drop --archive --gzip` → `systemctl start docrouter`. Works on the same or a fresh instance. |

Plus `docrouter-backup.timer` (daily, keeps the last 7). Local backups protect against a bad
upgrade or operator error, **not** against losing the volume: usage instructions tell buyers to
enable EBS snapshots (Data Lifecycle Manager or AWS Backup), to copy backups off-instance, and to
turn on termination protection (the root volume is deleted on termination).

**Rollback:** `docrouter-upgrade <previous version>` then `docrouter-restore <pre-upgrade backup>`
(migrations are forward-only, so restore the data too).

**MongoDB version:** pinned per DocRouter release line. A MongoDB **major** bump needs a
documented step (feature-compatibility version); avoid bumping the major within a minor DocRouter
release.

### Why other installs are not affected

- Outside `deploy/ami/`, only Phase 1 changes (opt-in: SMTP/none fallbacks keep SES behavior; the
  bootstrap password change is off unless `ADMIN_PASSWORD_CHANGE_REQUIRED=true`).
- The AMI reuses `docker-compose.embedded.yml` as-is; differences are in the overlay, so base compose
  changes flow into the AMI automatically. The nginx location blocks are the one copied piece and
  are checked for drift.
- Same container images as every other install.

### Tasks

1. Add `deploy/ami/files/{firstboot.sh,post-start.sh,docker-compose.ami.yml,nginx.ami.conf,docrouter.service}`.
2. Add `deploy/ami/files/{docrouter-backup,docrouter-upgrade,docrouter-restore}` and
   `docrouter-backup.{service,timer}`.
3. Release workflow step: build and attach `docrouter-ami-bundle-<version>.tar.gz` + `.sha256`.
4. Confirm `PUBLIC_URL=https://<host>` (no port) is correct for cookies, CORS and invitation links.
5. Confirm vector search indexes are recreated after `mongorestore` (Atlas search indexes may not be
   in `mongodump`; the `migrate` index reconcile should cover it).

### Follow-up (separate change, all installs)

Backend refuses to start when `ENV=prod` and `APP_SECRET` is the development default.

---

## Phase 3: AMI build pipeline with Packer

**Status (2026-12-10): first AMI built.** `make ami VERSION=v53.0.6 AMI_BUNDLE=local` (practice
build: v53.0.6 predates the bundle job) produced `ami-0b9c9042d35de198d` in 15 minutes: x86_64, IMDSv2
required, ENA, unencrypted, private, shared with the test account; Ubuntu 24.04.5, Docker 29.10.2,
Compose 5.8.1, Database Tools 100.20.1, six images pre-pulled. The ingestion role is applied
(`analytiq-terraform` b6eb605). Test launch (`deploy/ami/test/instance-test.sh`, `m6i.xlarge` in the
test account): 37 scripted checks pass — image hygiene, first boot and secrets, HTTPS, bootstrap
admin with forced password change, Secure cookie, cross-origin refusal, closed ports (8000, MongoDB
only on 127.0.0.1), IMDSv2, log rotation, backup and restore, stop/start with a new public address,
login throttling. Remaining Phase 4 items are manual (browser, webhook / SSRF, extraction, upgrade
between two releases, load test).

**AWS Marketplace mode (2026-12-10).** The first test launch showed the admin organization as
`individual` with 100 granted SPU credits: extraction would stop at 100 SPUs, with no way to buy
more on the AMI. `DEPLOYMENT_MODE=aws-marketplace` (set by `docker-compose.ami.yml`) makes every
organization Enterprise: new organizations (admin, registration, invitations, OAuth, the API),
startup conversion of existing ones, the API refusing other types and plan checkout, and a Billing
page that shows only usage. Separately, for every deployment: an organization whose type is
Enterprise is no longer blocked by credits when it has no Stripe subscription record (the plan
change only set the organization's type). The AWS settings accept only an S3 bucket, so the EC2
instance role provides the credentials (`credentials: instance_role`); the page text now explains
the instance role, the permissions (SES only when used) and that S3 only stages Textract input.

Earlier status (2026-12-08): files written and tested locally.
`deploy/ami/{docrouter.pkr.hcl,install.sh,cleanup.sh}` follow the design below, with these changes:
the build installs the **release bundle** (`-var bundle=…`; `make ami` downloads it from the GitHub
release and checks its SHA-256, or builds it from the checkout with `AMI_BUNDLE=local`) instead of
copying files; `install.sh` also runs `dist-upgrade`, installs MongoDB Database Tools from MongoDB's
apt repository, pre-pulls every image listed by `docker compose config --images` and fails if any
container or volume exists afterwards; `cleanup.sh` checks its own result. The release workflow has
an `ami-bundle` job (after `build-push`) that attaches the bundle to the GitHub release.
`deploy/ami/test/install-test.sh` runs both provisioners in a privileged Ubuntu 24.04 container with
systemd and Docker: 14/14 checks pass (units enabled and not started, no `/etc/docrouter` or `.env`,
6 images pre-pulled, no containers or volumes, Compose ≥ 2.24.4, `mongodump`, commands on PATH, log
rotation, no `authorized_keys`, empty machine-id). `packer validate` passes. The seller-account
Terraform (ingestion role, `ami.pkrvars.hcl`) is written in `analytiq-terraform`,
validated, not yet applied. `make tests-ami` runs all local AMI checks.

### Why Packer

[Packer](https://developer.hashicorp.com/packer) automates: launch a temporary EC2 instance →
SSH in → copy files and run scripts → snapshot as an AMI → terminate the instance. One config file
in the repo, reproducible, runs from a laptop or CI.

A Packer config has a **`source`** (where to build: region, base image, instance type, SSH user)
and a **`build`** (provisioners: copy files, run scripts).

Alternatives considered:

| Option | Pros | Cons |
|---|---|---|
| **Packer** (chosen) | One file in repo; laptop or CI; well documented | One new tool |
| AWS CLI script (run-instances + user data, wait, create-image, terminate) | No new tool | Hand-written waiting, error handling, cleanup; failures leave stray instances |
| EC2 Image Builder | Managed; scheduled rebuilds; built-in vulnerability scanning | More setup (recipes, components, IAM); config lives in AWS, not the repo |

Revisit Image Builder if monthly rebuilds for vulnerability findings become routine.

### Where the code lives (decided 2026-12-07)

Split by what each part is:

| Part | Repository | Why |
|---|---|---|
| Instance files (first boot, compose overlay, nginx, systemd units, backup / restore / upgrade scripts) and the Packer template (`deploy/ami/`) | **`doc-router` (public)** | Buyers have root on the instance and can read `/opt/docrouter/` anyway; the files change with the app, so one git tag describes the app and the AMI built from it; buyers (insurance, healthcare) can audit what runs in their account; on-prem users get the same scripts |
| AWS account specifics: Marketplace AMI ingestion role, build VPC / subnet if not the default VPC, the Packer variables file with account IDs, AMI sharing with the test account | **`analytiq-terraform` (private)**, as `applications/marketplace/` (was `applications/docrouter-marketplace/marketplace/`) + a module | Account IDs and role ARNs stay out of the public repo |

The Packer template takes everything account-specific as variables (`-var-file` from the private
side): no account IDs, ARNs or keys in `doc-router`. A separate private Packer repo was rejected:
two repositories to tag and keep in step, and a private copy of files every buyer can read. It
becomes worth it only if a build ever includes confidential parts (a licensing check, proprietary
DocRouter Delta components).

### One AMI for every region and instance type

- **One x86_64 AMI per release**, built in the seller account (532494506947) in `us-east-1`.
  Marketplace copies it to every region in the listing and attaches the product code; no
  per-region builds. Every listed instance type is x86_64, so the same AMI runs on all of them.
- A second AMI is needed only for another architecture (Graviton / arm64), not planned.
- Each release is a new build from a new git tag, submitted as a new version of the same product.
  The **version title is the git tag** (e.g. `v54.0.0`); it cannot be changed after submission.
- Regions: list all commercial regions with future-region support on; test in `us-east-1`,
  `us-west-2`, `eu-west-1` and one Asia region. Marketplace charges no per-region fee; the source
  AMI's snapshot in `us-east-1` is billed as normal EBS snapshot storage (delete retired versions).
  GovCloud needs a separate verified account; China regions are not part of AWS Marketplace.

### Files (`deploy/ami/`)

`docrouter.pkr.hcl`:

```hcl
packer {
  required_plugins {
    amazon = {
      source  = "github.com/hashicorp/amazon"
      version = ">= 1.3.0"
    }
  }
}

variable "version" { type = string }        # release tag to bake in, e.g. "v54.0.0"
# Account-specific values come from a variables file in analytiq-terraform (never committed here).
variable "region"    { default = "us-east-1" }   # Marketplace ingests from us-east-1
variable "subnet_id" { default = null }          # null: default VPC
variable "ami_users" { default = [] }            # account IDs to share with (the test account)

source "amazon-ebs" "docrouter" {
  region        = var.region
  subnet_id     = var.subnet_id
  ami_users     = var.ami_users
  instance_type = "t3.large"
  ssh_username  = "ubuntu"
  ami_name      = "docrouter-ce-${var.version}-{{timestamp}}"
  imds_support  = "v2.0"
  tags = {
    Name             = "docrouter-ce-${var.version}"
    DocRouterVersion = var.version
  }

  source_ami_filter {
    filters = {
      name                = "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"
      virtualization-type = "hvm"
      root-device-type    = "ebs"
    }
    owners      = ["099720109477"]           # Canonical
    most_recent = true
  }

  launch_block_device_mappings {
    device_name           = "/dev/sda1"
    volume_size           = 30
    volume_type           = "gp3"
    delete_on_termination = true
  }
}

build {
  sources = ["source.amazon-ebs.docrouter"]

  provisioner "shell" {                      # directory uploads need the destination to exist
    inline = ["mkdir -p /tmp/docrouter"]
  }
  provisioner "file" {
    source      = "files/"
    destination = "/tmp/docrouter"
  }
  provisioner "file" {
    source      = "../compose/docker-compose.embedded.yml"
    destination = "/tmp/docrouter/docker-compose.embedded.yml"
  }
  provisioner "shell" {
    script           = "install.sh"
    environment_vars = ["IMAGE_TAG=${var.version}"]
    execute_command  = "sudo -E bash '{{ .Path }}'"
  }
  provisioner "shell" {
    script          = "cleanup.sh"
    execute_command = "sudo bash '{{ .Path }}'"
  }
}
```

(Once the release bundle exists, the build can download it instead of copying files from the
working tree, so the AMI matches the published release exactly.)

`install.sh`:

```bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

# Docker Engine + Compose plugin from Docker's apt repo (current Compose, timely security fixes)
apt-get update
apt-get install -y ca-certificates curl
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# Compose >= 2.24.4 is required for !reset / !override in the overlay
v=$(docker compose version --short)
[ "$(printf '%s\n' 2.24.4 "$v" | sort -V | head -1)" = 2.24.4 ] || { echo "compose $v too old"; exit 1; }

# Bounded container logs (default json-file logs grow without limit)
cat > /etc/docker/daemon.json <<'EOF'
{ "log-driver": "json-file", "log-opts": { "max-size": "50m", "max-file": "5" }, "live-restore": true }
EOF
systemctl restart docker

install -d /opt/docrouter
cp -r /tmp/docrouter/. /opt/docrouter/
echo "$IMAGE_TAG" > /opt/docrouter/IMAGE_TAG
chmod +x /opt/docrouter/*.sh /opt/docrouter/docrouter-*
for s in docrouter-backup docrouter-upgrade docrouter-restore; do
  ln -sf /opt/docrouter/$s /usr/local/bin/$s
done

cd /opt/docrouter
F=(-f docker-compose.embedded.yml -f docker-compose.ami.yml)
# ENV/APP_SECRET are dummies for interpolation only (the overlay requires them); nothing starts
ENV=build APP_SECRET=build IMAGE_TAG="$IMAGE_TAG" docker compose "${F[@]}" pull   # bake images in
# Record exact digests for traceability (vulnerability reports, support)
ENV=build APP_SECRET=build IMAGE_TAG="$IMAGE_TAG" docker compose "${F[@]}" config --images | sort -u |
  xargs -n1 docker image inspect --format '{{index .RepoDigests 0}}' > /opt/docrouter/IMAGES.lock

install -m 644 docrouter.service docrouter-backup.service docrouter-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable docrouter docrouter-backup.timer   # enable, do NOT start
```

`cleanup.sh`:

```bash
set -euo pipefail
rm -rf /etc/docrouter /opt/docrouter/.env /tmp/docrouter   # no secrets in the image
docker volume prune -af                                    # no database in the image
rm -f /home/*/.ssh/authorized_keys /root/.ssh/authorized_keys
rm -f /root/.bash_history /home/*/.bash_history
rm -f /etc/ssh/ssh_host_*                                  # regenerated per instance by cloud-init
truncate -s 0 /etc/machine-id                              # unique machine-id per instance
rm -f /var/lib/dbus/machine-id
cloud-init clean --logs
```

### Two traps

1. **Never start the stack during the build.** If the backend starts, `setup_admin` creates the
   admin user with build-time credentials and bakes it into every buyer's copy. Only `pull` +
   `enable`. (The overlay's `:?` checks plus the dummy `ENV=build` would also put data in the wrong
   database.)
2. **`/etc/docrouter/` must not exist in the AMI**, or every buyer shares the same secrets and
   TLS key. `cleanup.sh` removes it; Phase 4 verifies it.

### Running

```bash
brew install packer                                 # once
cd deploy/ami
packer init .                                       # downloads the amazon plugin (once)
VARS=../../../analytiq-terraform/applications/marketplace/ami.pkrvars.hcl
packer validate -var version=v54.0.0 -var-file=$VARS .
AWS_PROFILE=analytiq-marketplace-admin packer build -var version=v54.0.0 -var-file=$VARS .   # ~10–15 min, prints AMI ID
```

Build in the **seller account, `us-east-1`** (the Marketplace ingests from there). The build
instance is temporary.

### Tasks

1. Add `deploy/ami/{docrouter.pkr.hcl,install.sh,cleanup.sh}` and a `README.md` (how to build, test, submit).
2. Pin `nginx`, `mongodb-community-server` and `mongodb-community-search` versions in
   `docker-compose.ami.yml` (Phase 1c); bump them
   deliberately per release (record in the README).
3. `makefile`: `ami: ; cd deploy/ami && packer build -var version=$(VERSION) .`
4. Make sure the `ghcr.io/analytiq-hub/doc-router-*` images for the tag are **public** (or log in
   during the build) so `pull` succeeds — also required by `docrouter-upgrade` on buyer instances.
5. Install MongoDB Database Tools (`mongodump` / `mongorestore`, Apache 2.0) on the host in
   `install.sh`: the slim `mongodb-community-server` image has none, and `docrouter-backup` /
   `-restore` need them (Phase 1c finding).
6. `analytiq-terraform`: `applications/marketplace/` with the AMI ingestion
   role (trusted service AWS Marketplace, managed policy `AWSMarketplaceAmiIngestion`; its ARN
   goes into the listing's version step) and `ami.pkrvars.hcl` (subnet,
   `ami_users = ["930338548263"]` for testing).
7. **AMIs are built by hand, for selected releases only** (decided 2026-12-08): not every tag
   becomes a Marketplace version. `make ami VERSION=vX.Y.Z` with the admin SSO profile; no Packer
   role in the seller account. The release workflow still attaches the bundle to every release
   (cheap, and `docrouter-upgrade` needs it). If builds ever move to CI: a Packer role with the
   minimal amazon-ebs permissions, trusted through GitHub OIDC (no stored keys), and a manually
   triggered (`workflow_dispatch`) workflow, not one on every tag.

---

## Phase 4: test and submit

### Test checklist (launch the AMI in a test account)

**Image hygiene (fresh launch, before first boot completes / by inspecting the AMI snapshot)**

- [ ] `/etc/docrouter/` absent; no `authorized_keys`, shell history, SSH host keys, or Docker volumes
- [ ] `/etc/machine-id` empty in the image; two instances get different machine IDs
- [ ] Image digests on the instance match `IMAGES.lock`; the stack starts with outbound internet blocked

**First boot and secrets**

- [ ] Instance boots, `docrouter.service` active, UI on `https://<public-dns>/`; `http://` redirects
- [ ] `secrets.env` present with mode 600; two instances have different `APP_SECRET` and TLS keys
- [ ] Simulate metadata failure (block 169.254.169.254 with iptables on first boot): unit fails,
      **no** `secrets.env` written; unblock and restart → recovers normally
- [ ] Sign in as `admin` / instance ID → change-password page on every route until changed
      (only "Sign out" otherwise); new password works; an API token created before the change no
      longer works after it
- [ ] After first start: `admin-initialized` exists, `ADMIN_PASSWORD` absent from `.env` and from
      `docker inspect` of backend / queue-worker / migrate
- [ ] Session cookie has `Secure` over HTTPS

**Networking and URLs**

- [ ] Ports 8000 and 27017/27018 not reachable from outside (and not bound on the host)
- [ ] Stop/start: still works, `PUBLIC_URL` updated, data intact, password unchanged
- [ ] VPC without DNS hostnames: `PUBLIC_URL` uses the public IP
- [ ] `override.env` with `PUBLIC_URL=https://docs.example.com` survives reboot; `ENV` /
      `APP_SECRET` lines in `override.env` are ignored
- [ ] Replacing `tls/cert.pem` + `key.pem` with a real certificate works after restart
- [ ] `nginx.ami.conf` location blocks match `deploy/compose/nginx.conf` (scripted diff)

**Security (Phase 0 on the AMI)**

- [ ] Password change signs out a second browser; old cookie value replayed → 401
- [ ] Repeated wrong passwords for `admin` → 429
- [ ] No session token visible in browser devtools (JS state / network responses)
- [ ] Webhook / HTTP node to `http://169.254.169.254/`, `http://backend:8000/`, `http://mongodb:27017/` refused
- [ ] Cross-origin POST with the session cookie → 403

**App behavior without AWS**

- [ ] No AWS credentials: app starts cleanly; no code path calls AWS by default
      (`AsyncAWSClient` raises at init without credentials — confirm nothing triggers it)
- [ ] Email `none`: admin creates user, invite link copy works, Register hidden
- [ ] SMTP configured in UI: test email, registration, invitation emails work
- [ ] Upload + extraction with an Anthropic/OpenAI key entered in the UI

**Operations**

- [ ] `docrouter-upgrade <next version>` from the previous AMI: data, users, and stored LLM keys
      intact; migrations applied; a failed download/pull leaves the running stack untouched
- [ ] `docrouter-backup` → `docrouter-restore` onto a **fresh** instance: data present, stored keys
      decrypt, vector search works
- [ ] Rollback (`docrouter-upgrade <old>` + restore) works
- [ ] Backup timer runs and keeps 7 backups
- [ ] Container logs rotate (`/etc/docker/daemon.json` limits applied)
- [ ] Load test on `t3.xlarge` and `m6i.xlarge` (OCR + extraction + vector search) without OOM kills

### Submission

1. Management Portal → **Server products → AMI** → run the Marketplace AMI scan on the image.
2. Listing: title, short/long description, logo, EULA, support contact, usage instructions
   (open `https://<public DNS>/`, accept the self-signed certificate, sign in with instance ID and
   set a new password; add users or configure SMTP under Settings; custom domain via
   `override.env` + certificate files or an ALB; upgrades with `docrouter-upgrade`; backups and EBS
   snapshots; enable termination protection), supported instance types (see below), security group
   (443 + 80 + 22), regions.
3. **Instance types:** minimum 16 GB RAM. Container memory limits total ≈ 8.1 GB (frontend 1G,
   backend 2G, queue-worker 2G, mongod 1G, mongot 2G, nginx 128M) plus OS and Docker, so 8 GB
   instances are too tight. Supported: `t3.xlarge` (evaluation), `m6i.xlarge` (**recommended**),
   `m6i.2xlarge` (heavy OCR / many users), optionally `m7i.xlarge` / `m7i.2xlarge` (newer
   generation). All x86_64. Pricing is set per instance type, and instance types can only change
   every 90–120 days, so pick the list once. Confirm with the Phase 4 load test.
4. Pricing: hourly per instance type (metered automatically for AMIs), optional annual,
   free trial. Per-document pricing tied to SPUs would need the Marketplace Metering API — later.
5. Support channel: Marketplace does not share buyer contact details — show the support email on
   the in-app welcome screen.
6. **Listing assets** (in `docrouter.github.io/_brand/products/docrouter-community-edition/`):
   listing text (title, descriptions, highlights, categories, keywords, support, usage
   instructions), logos (`logo-square.png` is the product logo; `../company/company-logo-220.png`
   the seller profile logo) and screenshots. Retake the screenshots with
   `tests-ui/demo/marketplace-ce/shoot.ts`. The demo videos on docrouter.ai show DocRouter Delta,
   not Community Edition: do not use them for this listing.
7. **Seller setup status (2026-12-07):** seller registered ("Analytiq Hub LLC DBA DocRouter AI");
   product creation in Partner Central required completing the public profile. Product creation
   now lives in AWS Partner Central → Products and services; the version step (and with it
   pricing, EULA and refund policy) needs the built AMI and the ingestion role ARN.

---

## Phase 5 (release 2): AMI + CloudFormation with Textract and Bedrock

- Delivery changes to **AMI + CloudFormation template**: IAM instance role + instance profile,
  S3 bucket, security group, EC2 instance.
- Least-privilege policy (AWS reviewers read it):
  - Textract: `AnalyzeDocument`, `StartDocumentAnalysis`, `GetDocumentAnalysis`
    (plus `DetectDocumentText` / `StartDocumentTextDetection` / `GetDocumentTextDetection` if used)
  - Bedrock: `InvokeModel`, `InvokeModelWithResponseStream`, scoped to Anthropic Claude model and
    inference-profile ARNs
  - S3: object read/write on the one bucket only
- **IMDSv2 hop limit = 2** on the instance (`MetadataOptions.HttpPutResponseHopLimit: 2`), otherwise
  containers cannot reach the instance role credentials.
- Pass `AWS_S3_BUCKET_NAME` via the template (into `override.env`); leave static keys empty so the
  default chain is used.
- The template can also enable a DLM snapshot policy for the instance volume and ship
  `docrouter-backup` output to the S3 bucket (off-instance backups).
- Listing notes: Textract/Bedrock usage is billed to the buyer's AWS account; Claude model access
  must be enabled in Bedrock first. List only regions where Textract and Bedrock Claude are both
  available.
- No credential code changes expected (default-chain fallback already exists).

## Phase 6 (later): container listing

- Helm chart (`deploy/charts/doc-router`) on EKS as a Marketplace container product.
- **All** images (incl. MongoDB, nginx) must be pushed to the Marketplace-provided ECR repositories;
  pulls from GHCR are not allowed.

---

## Decisions

| Topic | Decision |
|---|---|
| HTTPS for release 1 | Self-signed certificate generated at first boot; 80 → 443 redirect; buyer can replace the certificate or front with ALB + ACM. Let's Encrypt later. |
| Admin first-login password | UI asks at first sign-in (cannot be dismissed); backend does not block; the first change revokes the account's API tokens (Phase 1b). |
| Upgrades | In place via `docrouter-upgrade` using a signed-by-checksum release bundle; new-instance moves via backup/restore. |
| Instance sizing | Minimum 16 GB; `m6i.xlarge` recommended. |
| Session expiry rollout (S1) | No forced sign-in: legacy cookie tokens are upgraded in place until a cutoff (first start + TTL). |
| API token controls (S10) | Implemented now, no backward compatibility: non-sysadmin account tokens are deleted. |
| Email settings precedence | `EMAIL_TRANSPORT` env is a hard override; otherwise DB wins once saved, env only seeds. |
| AMI code location | Instance files and Packer template public in `doc-router/deploy/ami/`; account-specific roles and variables private in `analytiq-terraform` (Phase 3). |
| AMI count | One x86_64 AMI per release for all regions and instance types; version title = git tag. |
| Product names | Marketplace listing: **DocRouter Community Edition** (this AMI). A future enterprise product: **DocRouter Delta**. The in-app brand stays **Smart Document Router** (`APP_NAME` unchanged). |
| MongoDB distribution | Community Server + Community Search (SSPL) in the AMI and the embedded compose; `mongodb-atlas-local` only for local development (Phase 1c). |

## Open questions

1. ~~**MongoDB image license**~~ — **resolved (2026-12-06): `mongodb-atlas-local` may not ship** (its
   `mongot` is licensed for development/testing only and may not be distributed or commercialized).
   Replaced by MongoDB Community Server + Community Search (SSPL): see Phase 1c. Remaining: a short
   SSPL confirmation from MongoDB or counsel before listing.
2. **Workers:** the embedded compose sets `DOCROUTER_WORKERS_ENABLED=0` on the backend and runs a
   separate `queue-worker` — confirm throughput on one instance in the load test.
3. **Pricing model** and free-trial length.
4. **`mongot` source availability:** the SSPL (GPLv3-based) requires that recipients can get the
   source of what is distributed. mongod's source is on GitHub; confirm where `mongot` (Community
   Search) source is published, as part of the SSPL question to MongoDB / counsel.
5. **Off-instance backups in release 1:** with no IAM role, backups stay on the instance unless the
   buyer copies them off or attaches a role. Is documentation enough, or should
   `docrouter-backup` accept an `s3://` destination when credentials are present?
