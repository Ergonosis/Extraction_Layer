# Portal security notes

Local Python commands require `FLASK_ENV=development`; set `export FLASK_ENV=development`
in your shell first. Pytest sets it itself. The production image sets `FLASK_ENV=production`.

## Applying the schema (local)

PostgreSQL must be running. Then from the repo root:

```bash
uv run flask --app src.api.app:create_app db upgrade
```

Use `EXTRACTION_PORTAL_DATABASE_URL` in the gitignored `.env.secret` if needed. Local default is `postgresql://portal:portal@localhost:5434/portal` (Docker `extraction-portal-postgres`). Do not use ports 5432/5433. Production uses Cloud SQL.

## Shared sessions and rate limits

PostgreSQL is the default for both `SESSION_BACKEND=sqlalchemy` and
`RATELIMIT_STORAGE_BACKEND=sqlalchemy`. The migration Job creates `sessions`
and `rate_limit_buckets` before API instances start. Sessions use one fixed
model and do not create tables at application startup. Login rotation and
logout delete the old server-side session; deletion failures are not hidden.

Rate limits retain the existing fixed-window quotas and use atomic PostgreSQL
upserts with database time. Their engine shares the application's connection
pool. Cross-instance correctness and Redis equivalence still need real database
tests before first launch; mock tests do not prove SQL atomicity.

Redis remains an explicit fallback: select `redis` for the relevant backend and
provide `REDIS_URL`. Never expose Redis publicly or silently use `memory://`.
Session cookies always use the name `__session`, which Firebase Hosting forwards.

## Multi-organization tenancy (issue #30)

The portal uses **shared-schema** tenancy: one Cloud SQL / Postgres database, every tenant row tagged with `organization_id`. There is no database-per-customer.

### Mapping

| Concept                              | Storage                                                                           |
| ------------------------------------ | --------------------------------------------------------------------------------- |
| Microsoft Entra tenant (`tid` claim) | `organizations.ms_tenant_id` (unique)                                             |
| Signed-in person (`oid` claim)       | `users` row scoped by `(organization_id, ms_oid)`                                 |
| Plaid / MS Graph connection          | `integrations` row per `(user_id, provider)`, also stamped with `organization_id` |

SSO (`complete_sso_login`) looks up an existing org from `tid` and never creates one. Only active members of that org, or users accepting a valid invitation for that tenant and email address, can sign in. Ergonosis admins create organizations. Invitations are single-use, expire after 7 days, and are stored only as SHA-256 hashes. The session stores only `user_id`, `organization_id`, and `session_version`. Portal SSO authority is `https://login.microsoftonline.com/organizations` — **not** a single `EXTRACTION_PORTAL_MSGRAPH_TENANT_ID`. Optional `MS_TENANT_ALLOWLIST` restricts which Entra tenants may sign in.

### Isolation rules

- `login_required` rejects sessions whose `organization_id` does not match the user row, whose user was removed, or whose `session_version` is stale.
- Integrations / Plaid / MS Graph services load rows with **both** `user_id` and `organization_id`.
- `ensure_provider_rows` calls `require_matching_org` so a mismatched id pair fails closed (HTTP 403).
- Plaid and Graph tokens stay **per-user inside an org** (delegated consent). In the portal they are not shared org-wide. A `card_id` resolves only among the caller's own Plaid cards.
- In production, every Plaid card in an organization is also available to the unification pipeline, which treats that organization's transactions as firm-wide.
- Organization admins can invite and remove only regular members of their own organization. Only Ergonosis admins assign organization admins.
- Out of scope for #30: DB-per-tenant.

### GCP cost tiers (planning)

Historical estimates below describe the previous Redis/Memorystore stack, not quotes for the new Firebase + Cloud SQL deployment. **Plaid usage is billed separately.**

| Tier   | Approx. GCP / month | Shape                                                        |
| ------ | ------------------- | ------------------------------------------------------------ |
| Small  | ~$40–90             | Single Cloud Run service, small Cloud SQL, Redis/Memorystore |
| Medium | ~$150–400           | Multi-instance Cloud Run, larger SQL, Memorystore            |
| Large  | ~$500–2,000         | HA Cloud SQL, more Redis capacity, autoscaling               |

Production checklist for multi-instance scale:

- [ ] `EXTRACTION_PORTAL_DATABASE_URL` points at Cloud SQL (business data, sessions, rate limits)
- [ ] Both backends use PostgreSQL, or an explicitly configured Redis fallback
- [ ] Session cookie name is `__session` and API responses use `Cache-Control: no-store`
- [ ] Connection pool caps fit the database budget
- [ ] Cloud Run injects secrets through the YAML `secretKeyRef` bindings
- [ ] `MS_TENANT_ALLOWLIST` set if you must restrict which companies can sign in

```bash
uv run python -m tests.integration.verify_portal_tenancy
```

### GCP deploy scripts (issue #48)

Backend build and Cloud Run Service deployment are defined in
`.github/workflows/deploy-backend.yaml` and `infra/portal/cloudrun.yaml`.
Database migration remains under `deploy/`.

## Production GCP hardening (issue #33)

App-layer cookies/CSRF/rate limits/Fernet are covered by #20 / #28. This section covers **network posture, SPA CSP, audit logs, and monitoring**. Cloud Armor / WAF is **deferred** (see below).

### Cloud SQL and optional private Redis

| Resource    | Production pattern                                                                                                                                          |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Cloud SQL   | Private IP **or** Unix socket via Cloud SQL connector: `postgresql://USER:PASS@/DB?host=/cloudsql/PROJECT:REGION:INSTANCE`                                  |
| Memorystore | Private VPC IP, e.g. `redis://10.x.x.x:6379/0` (enable AUTH when available); **not** a public `:6379`                                                       |
| Cloud Run   | Built-in Cloud SQL socket; private networking is needed only for private SQL or optional Redis                                                              |
| Secrets     | Cloud Run `secretKeyRef` injection, runtime SA with `roles/secretmanager.secretAccessor`, `roles/cloudsql.client`, and a narrow role for Plaid card secrets |

TLS terminates at Cloud Run / HTTPS load balancer. `FLASK_ENV=production` automatically enables Secure cookies, which the production boot guard checks (see `src/api/app.py`). Never set `ENABLE_DEV_LOGIN` in production.

### Content-Security-Policy (SPA)

Firebase Hosting serves the SPA and sets its CSP and security headers. Flask also sets API security headers in `src/api/middleware.py`; private API responses always use `Cache-Control: no-store`.

| `CSP_MODE`    | Behavior                                                  |
| ------------- | --------------------------------------------------------- |
| _(empty)_     | `enforce` when `FLASK_ENV=production`, else `report-only` |
| `report-only` | `Content-Security-Policy-Report-Only` (safe to test)      |
| `enforce`     | `Content-Security-Policy`                                 |
| `off`         | No CSP header                                             |

Default policy (`src/api/csp.py`) allows `'self'` plus Plaid Link and Microsoft login/Graph hosts. Override with `CSP_POLICY` only if you know you need a different allowlist. After changing CSP, re-test Connect flows for Plaid and Entra.

### Audit logging

Structured JSON lines go to logger `portal.audit` (stdout → Cloud Logging on Cloud Run). Helper: `src/api/audit.py` → `audit(event, user_id=..., organization_id=..., **extra)`.

Events include: `auth.login.success` / `auth.login.failure` / `auth.logout`, `org.created` / `user.created`, `plaid.connect.*` / `plaid.disconnect` / `plaid.export`, `msgraph.connect.*` / `msgraph.disconnect` / `msgraph.permissions.*` / `msgraph.export`.

**Never** put tokens, cookies, CSRF values, or Fernet material in audit fields (keys containing those substrings are stripped).

### Recommended Cloud Logging alert (at least one)

Create a log-based metric + alerting policy on:

```text
jsonPayload.event="auth.login.failure"
OR textPayload:"auth.login.failure"
```

(Adjust for your Cloud Run log format — many setups parse JSON stdout into `jsonPayload`.) Alert when count exceeds a small threshold over 5–15 minutes (auth abuse / credential stuffing). Optional second alert: spike of HTTP `429` or `403` on `/api/auth/*`.

Also watch Cloud Monitoring for Cloud SQL / Memorystore connectivity errors and Secret Manager access denials.

### Cloud Armor / WAF — deferred

**Decision (issue #33):** defer Cloud Armor until a public multi-tenant launch. App-level `flask-limiter` remains the primary rate control. Revisit Armor (edge bot/IP rules) when exposing a custom domain to the open internet; document any policy alongside this section.

```bash
uv run python -m tests.integration.verify_portal_security_audit
```

## CSRF

Mutating requests (`POST` / `PUT` / `DELETE` / `PATCH`) must send header `X-CSRF-Token` matching the token from `GET /api/auth/csrf-token` (stored in the server session). Missing/invalid token returns `403`.

## Session cookies

- `HttpOnly`, `SameSite=Lax`
- Cookie name: `__session`
- `Secure` is on exactly when `FLASK_ENV=production`
- Lifetime: 8 hours

## Loading secrets from GCP

Cloud Run injects secrets through the `secretKeyRef` bindings in `infra/portal/cloudrun.yaml`. Application code reads the resulting environment variables. Its only direct Secret Manager calls write and delete per-card Plaid tokens (see Plaid Link lifecycle). Flask's `SECRET_KEY` reads `EXTRACTION_PORTAL_FLASK_SECRET_KEY`. The migration Job injects Flask, Fernet, and database secrets through `deploy/render-sql-job.py`.Locally, keep credentials in the gitignored `.env.secret`; `.env`, `.env.prod`, and `.env.dev` contain only non-secret settings.

## Fernet key (`EXTRACTION_PORTAL_FERNET_KEY`)

Plaid and Microsoft Graph tokens are encrypted at rest with Fernet (symmetric AES). The key lives in **Google Cloud Secret Manager** in production. Local development may use a `.env.secret` value; that is not acceptable in production.

Generate a key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store the output in Secret Manager (and locally in `.env.secret` for dev only). Never commit the key. Never log plaintext tokens or the key.

## Rotating `EXTRACTION_PORTAL_FERNET_KEY`

App decrypt supports a rotation window: primary `EXTRACTION_PORTAL_FERNET_KEY` plus optional comma-separated `EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS` (decrypt-only fallbacks via `MultiFernet`). Encrypt always uses the primary key.

### Dry-run / apply script

```bash
# Generate new key
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# Dry-run (no DB writes): current key decrypts, new key re-encrypts in memory
set EXTRACTION_PORTAL_FERNET_KEY=<current-key>
set EXTRACTION_PORTAL_FERNET_NEW_KEY=<new-key>
uv run python -m scripts.rotate_fernet_keys --dry-run

# Apply re-encryption to all Plaid + MS Graph credential blobs
uv run python -m scripts.rotate_fernet_keys --apply
```

### Production cutover

1. Store the new key in Secret Manager; keep the old version readable.
2. Run `--dry-run`, then `--apply` against the DB.
3. Configure `EXTRACTION_PORTAL_FERNET_KEY` to reference the new key; set `EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS` to the old key briefly, then deploy a new Cloud Run revision so instances receive the updated environment.
4. Confirm a sample `decrypt_token` / status refresh succeeds.
5. Clear `EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS` and disable the old Secret Manager version.

If the only copy of `EXTRACTION_PORTAL_FERNET_KEY` is lost, stored tokens cannot be recovered. Users must reconnect Plaid and Microsoft Graph.

## Flask `SECRET_KEY`

Used to sign sessions. Cloud Run injects it from Secret Manager in production. After rotating the secret, deploy a new revision to refresh the environment. Rotating it invalidates existing sessions (users sign in again). That is expected.

## Microsoft Entra SSO (portal login)

Register a **multi-tenant** app registration in Entra ID (“Accounts in any organizational directory”).

Set `MS_REDIRECT_API_PATH` and `MS_GRAPH_REDIRECT_API_PATH` in the root `.env`. The API dynamically prepends the incoming request origin (validated against `CORS_ORIGINS`) to both paths. Register the resulting full URLs for every portal domain in Entra. Locally, the SSO redirect is `http://localhost:5175/api/auth/callback` through the Vite `/api` proxy, so the session cookie is set on the SPA origin. Portal Vite uses port **5175** (`strictPort`) to avoid clashing with other apps on 5173.

Required app env vars:

- `EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID` (loaded from the root `.env`, not Secret Manager)
- `EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET` (Secret Manager in production)
- Optional: `MS_TENANT_ALLOWLIST` (comma-separated tenant IDs; empty = no additional tenant restriction beyond existing organizations)
- Optional: `PORTAL_POST_LOGIN_PATH` (default `/connections`)

SSO uses authority `https://login.microsoftonline.com/organizations` and scopes `openid profile email`. The portal session stores only `user_id`, `organization_id`, and `session_version` — the Microsoft SSO access token is **not** persisted.

Verify without a real Entra redirect:

```bash
uv run python -m tests.integration.verify_portal_auth
```

## Plaid Link lifecycle (`/api/plaid/*`)

- `POST /connect` (10/min), `POST /exchange` (5/min), `POST /disconnect` (5/min) require login + CSRF.
- `GET /status` (15/min) requires login; never returns access tokens.
- Each user can link several cards. One card is one Plaid Item, stored as one `plaid_credentials` row with a random 32-character hex `card_id`.
- `POST /connect` with a `card_id` opens Link in update mode and keeps the card's ID and token. `POST /disconnect` and `POST /export` take a `card_id`; it may be omitted only when the caller has one card. `GET /status` checks every card.
- `POST /exchange` rejects a card whose institution and accounts match one already linked in the organization (409) and removes the new Item.
- Access tokens are Fernet-encrypted into `plaid_credentials.access_token_enc` before any DB write. Plaintext exists only in memory for Plaid API calls and the Secret Manager sync below.
- **Pipeline sync** (`src/api/plaid_bp/secret_store.py`): when `APP_ENV=prod`, each token is also written to Secret Manager as `PLAID_CARD_TOKEN__ORG_{organization_id}__CARD_{card_id}` with labels `kind=plaid-card-token` and `org_id`. `PLAID_SECRET_SYNC_ENABLED` overrides the default. The portal never reads these secrets. Failed writes are retried on the next status check and when the organization starts unification. Disconnecting a card or removing its user deletes the secret first and fails with 503 if that is not possible.
- Local/sandbox: set `EXTRACTION_PORTAL_PLAID_CLIENT_ID`, `EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET`, `PLAID_ENV=sandbox`, and `EXTRACTION_PORTAL_FERNET_KEY`.

```bash
uv run python -m tests.integration.verify_portal_plaid
```

## MS Graph lifecycle (`/api/msgraph/*`)

- `POST /connect` (10/min) validates scopes against the hardcoded allowlist, stores OAuth `state` in session, returns `authorize_url`. CSRF required.
- `GET /callback` (5/min) exchanges the auth code; Fernet-encrypts access + refresh tokens before DB write; upserts `ms_graph_permissions`.
- `POST /disconnect` (5/min) deletes credentials **without decrypting** and clears permissions. CSRF required.
- `GET /status` (15/min) refreshes via MSAL; re-encrypts rotated tokens; sets `reauth_required` on failure. Never returns tokens.
- Register the full Graph redirect URL (`<portal-origin>` + `MS_GRAPH_REDIRECT_API_PATH`) for every portal domain in the Entra app; locally this is `http://localhost:5175/api/msgraph/callback`.

```bash
uv run python -m tests.integration.verify_portal_msgraph
```

### Permission selector (issue #26)

- `GET /permissions/available` (30/min): allowlist + `is_active` flags.
- `PUT /permissions` (10/min, CSRF): toggle `is_active` for already-granted scopes; if new scopes are needed, returns `consent_required` + `redirect_url` for incremental consent.

```bash
uv run python -m tests.integration.verify_portal_msgraph_permissions
```

### Data export wiring (issue #27)

- `POST /api/plaid/export` (10/min, CSRF): decrypts the Plaid access token in memory, calls `src.plaid.extractors.plaid_ext.fetch_and_store`, returns `filename`, export JSON, item metadata, and integration status. Request-scoped temporary files are deleted before returning.
- `POST /api/msgraph/export` (10/min, CSRF): decrypts the Graph access token in memory, calls `src/microsoft/ms_graph_email_client.py` (profile / mail / calendar). Request `include_*` flags are a wish list; pulls are gated by `scopes_granted` ∩ `is_active`.
- Plaintext tokens must never appear in responses, logs, or export JSON.

```bash
uv run python -m tests.integration.verify_portal_exports
```

## LOCAL ONLY — auth bypass (never in production)

One development escape lets you use the portal without Microsoft SSO:

### `ENABLE_DEV_LOGIN` (real session, no Entra)

In repo-root `.env.dev` (local only):

```env
FLASK_ENV=development
ENABLE_DEV_LOGIN=true
```

Then the login page shows **Continue as local dev user**, which calls `POST /api/auth/dev-login` and creates a session as `dev@localhost`.

- App **refuses to start** if `ENABLE_DEV_LOGIN=true` and `FLASK_ENV=production`.
- Startup prints a loud stderr warning when enabled.
- `GET /api/health` and `GET /api/auth/dev-status` report `dev_login_enabled`.
- Orange **DEV AUTH BYPASS** banner appears in the UI while enabled.

### Pre-production checklist

- [ ] `ENABLE_DEV_LOGIN` unset or `false`
- [ ] `/api/health` shows `"dev_login_enabled": false`
- [ ] No orange **DEV AUTH BYPASS** banner in the UI

## Security hardening audit (issue #28)

Verified locally with `uv run python -m tests.integration.verify_portal_security_audit` (and prior issue scripts). Gaps closed in this issue are called out below.

### Cookies / sessions

| Check                                             | Status                                                                  |
| ------------------------------------------------- | ----------------------------------------------------------------------- |
| `HttpOnly`, `SameSite=Lax`                        | Verified (config)                                                       |
| `Secure` in production                            | Enforced by production boot guard + default when `FLASK_ENV=production` |
| 8h session lifetime → `/auth/me` 401 when expired | Lifetime configured 8h; logout / missing session returns 401            |
| Session ID changes after `/auth/callback`         | `regenerate_session()` on SSO + dev-login                               |
| Logout destroys server-side session               | `destroy_session()` deletes the PostgreSQL/Redis record + rotates sid   |

### CSRF

| Check                                              | Status                     |
| -------------------------------------------------- | -------------------------- |
| POST/PUT/DELETE/PATCH require `X-CSRF-Token` → 403 | Verified                   |
| GET does not require CSRF                          | Verified                   |
| Axios interceptor sends CSRF on mutations          | `portal/src/api/client.ts` |

### Rate limits

| Endpoint class                                   | Limit    |
| ------------------------------------------------ | -------- |
| Default / reads                                  | 30/min   |
| `/auth/login`                                    | 10/min   |
| Auth/Graph callbacks, Plaid exchange/disconnect  | 5/min    |
| Mutations (connect, export, permissions, logout) | 10/min   |
| Plaid/MS Graph status                            | 15/min   |
| Burst → 429                                      | Verified |

### Encryption / secrets

| Check                                         | Status                                                                                                     |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| No endpoint returns tokens/secrets/keys       | Audited (`/auth/me`, integrations, exports)                                                                |
| Cloud Run injects secrets from Secret Manager | Boot refuses production without real `SECRET_KEY`, `EXTRACTION_PORTAL_FERNET_KEY`, `SESSION_COOKIE_SECURE` |
| Fernet rotation dry-run                       | `scripts/rotate_fernet_keys.py` + `EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS`                                 |

### Response security

| Check                                      | Status                                        |
| ------------------------------------------ | --------------------------------------------- |
| HSTS, nosniff, DENY frame, Referrer-Policy | Middleware                                    |
| Errors never leak stack/SQL/paths/keys     | Generic JSON 500 handler; DEBUG/PROPAGATE off |
| CORS restricted to portal origins          | `CORS_ORIGINS` (default localhost:5175)       |

### Input validation

| Check                               | Status                                                       |
| ----------------------------------- | ------------------------------------------------------------ |
| Reject unexpected JSON fields → 400 | Plaid/MS Graph mutation bodies allowlisted                   |
| Enums / lengths / structure         | Existing scope allowlists + public_token checks              |
| OAuth `state` single-use            | SSO + MS Graph callbacks `session.pop` state before exchange |

```bash
uv run python -m tests.integration.verify_portal_security
uv run python -m tests.integration.verify_portal_security_audit
```

## Secret naming

Use these environment variable names:
`EXTRACTION_PORTAL_FLASK_SECRET_KEY`, `EXTRACTION_PORTAL_FERNET_KEY`,
`EXTRACTION_PORTAL_DATABASE_URL`, `EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET`, `EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET`, `EXTRACTION_PORTAL_PLAID_PRODUCTION_SECRET`,
`EXTRACTION_PORTAL_STRIPE_SANDBOX_SECRET`, `EXTRACTION_PORTAL_STRIPE_SANDBOX_WEBHOOK_SECRET`,
`EXTRACTION_PORTAL_STRIPE_PRODUCTION_SECRET`, `EXTRACTION_PORTAL_STRIPE_PRODUCTION_WEBHOOK_SECRET`.
Stripe credentials are selected by `STRIPE_ENV`; Publishable Keys stay in ordinary environment configuration.
Cloud Run injects `EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET` from the dedicated
Secret Manager with the same ID.
`EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID` is a non-secret setting loaded from the
root `.env`; it is not read from Secret Manager.
There are no *_SECRET_ID or *_SECRET override variables. Client IDs use
EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID and EXTRACTION_PORTAL_PLAID_CLIENT_ID. Flask's required SECRET_KEY config
reads EXTRACTION_PORTAL_FLASK_SECRET_KEY. Existing local .env.secret files must adopt
these names; old aliases are not supported. Shared cloud credentials are unchanged.
