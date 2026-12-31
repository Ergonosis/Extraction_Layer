# Deploy portal to GCP + Firebase

**Target layout**

| Piece                    | Role                                                                     |
| ------------------------ | ------------------------------------------------------------------------ |
| **Firebase Hosting**     | Static SPA (`portal/dist`), CDN, independent frontend releases           |
| **Cloud Run**            | API-only image, multiple instances                                       |
| **Cloud SQL PostgreSQL** | Business data + server-side sessions + rate limits + session revocations |

Same-origin cookies work because Hosting rewrites `/api/**` to Cloud Run and the session cookie is named `__session` (Firebase forwards that name).

**Not used for first launch:** Memorystore Redis, VPC Connector, Cloud Storage, workers/queues, Cloud Armor. SQL networking uses **Direct VPC egress** (private IP + Auth Proxy sidecar), not a VPC Connector.

## What is in git

| Path                                             | Role                                                                                    |
| ------------------------------------------------ | --------------------------------------------------------------------------------------- |
| `infra/portal/Dockerfile`                        | API-only Python/gunicorn image (no SPA)                                                 |
| `infra/portal/cloudrun.yaml`                     | Cloud Run Service spec (image digest patched by CI)                                     |
| `firebase.json`                                  | Hosting public dir, `/api/**` → Cloud Run, SPA fallback, CSP                            |
| `.github/workflows/deploy-portal-backend*.yaml`  | Build & deploy API via `_reusable-deploy-portal-backend.yaml` (Prod & Staging)          |
| `.github/workflows/deploy-portal-frontend*.yaml` | Build SPA & deploy Hosting via `_reusable-deploy-portal-frontend.yaml` (Prod & Staging) |
| `src/api/startup_migrate.py`                     | Concurrency-safe startup Alembic migrations (`pg_advisory_lock`)                        |
| `deploy/build-portal-local.sh` / `.ps1`          | Local `portal/dist` build (bun)                                                         |

`.env` holds shared non-secret defaults; `.env.staging` and `.env.prod` hold environment-specific runtime and deployment parameters used by workflows (`.env.dev` is local-only).

## Startup migrations

- **Startup migrations (`src/api/startup_migrate.py`)**: On PostgreSQL, `create_app()` runs `alembic upgrade head` once per process under `pg_advisory_lock`, eliminating the need for a blocking pre-deploy Cloud Run migrate Job.

## Dedicated Portal Entra app (required for SSO)

Create a **new** multi-tenant Microsoft Entra app registration used **only** by Extraction Layer. Do **not** change the shared `Ergonosis_data_getter` app (`d0130a30-5dad-4987-b43e-d559aa82871b`) or its job secrets.

1. Supported account types: accounts in any organizational directory (multi-tenant), matching authority `https://login.microsoftonline.com/organizations`.
2. Web redirect URIs:
   - `https://[host]/api/auth/callback`
   - `https://[host]/api/msgraph/callback`
3. Delegated permissions (admin consent as required): `User.Read`, `Mail.Read`, `Calendars.Read`, `Files.Read`.
4. Create a client secret for this Portal app only.
5. Set the non-secret `EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID` in the root `.env`; it is not read from Secret Manager. Store the Portal client secret in the dedicated GCP Secret Manager ID `EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET`; Cloud Run injects it as the environment variable of the same name. Leave the shared job secrets unchanged.
6. Confirm the root `.env` has:
   - `MS_AUTHORITY`
   - `MS_REDIRECT_API_PATH`
   - `MS_GRAPH_REDIRECT_API_PATH`
7. Optional: `MS_TENANT_ALLOWLIST` for an explicit tenant allowlist.

Acceptance: browser SSO, consent, optional tenant allowlist, and Graph connect succeed against the **Portal** app; shared job registration remains untouched.

## One-time GCP / Firebase setup

1. **Project + APIs:** Cloud Run, Artifact Registry, Cloud SQL Admin, Secret Manager, Firebase Hosting.
2. **Artifact Registry** (Docker) for the API image.
3. **Cloud SQL (Postgres)** private IP, Direct VPC egress from Cloud Run (no VPC Connector).
4. **Runtime service account** with `secretmanager.secretAccessor` and `cloudsql.client`.
5. **Secrets** in Secret Manager (Portal IDs): `EXTRACTION_PORTAL_FLASK_SECRET_KEY`, `EXTRACTION_PORTAL_FERNET_KEY`, `EXTRACTION_PORTAL_DATABASE_URL`, `EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET`, `EXTRACTION_PORTAL_PLAID_CLIENT_ID`, `EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET`, `EXTRACTION_PORTAL_PLAID_PRODUCTION_SECRET`, `PLAID_ENV`, `EXTRACTION_PORTAL_STRIPE_SANDBOX_SECRET`, `EXTRACTION_PORTAL_STRIPE_SANDBOX_WEBHOOK_SECRET`, `EXTRACTION_PORTAL_STRIPE_PRODUCTION_SECRET`, `EXTRACTION_PORTAL_STRIPE_PRODUCTION_WEBHOOK_SECRET`.
6. **Firebase:** use `GCP_PROJECT_ID` from `.env` with the deployment command's `--project` flag; keep `firebase.json` `run.serviceId` / `region` aligned with Cloud Run.
7. **GitHub WIF** bindings for the repository (backend + Firebase deploy SA as configured in workflows).

## Organization onboarding and invitations

Microsoft SSO no longer creates organizations or users on its own. Existing organizations and users keep their access after migration `005_crm_extracts`.

1. An Ergonosis admin opens **Ergonosis Admin**, selects **Create organization**, and enters the organization name, Microsoft tenant ID, and initial organization admin's email.
2. The **Users** tab on **Ergonosis Admin** invites members or organization admins. The **Users** tab on **Organization Admin** invites regular members only.
3. Invitees open the emailed link and sign in with a Microsoft account from that organization's tenant. Invitations expire after 7 days and can be used once.

Invitation emails reuse the billing SMTP settings: `BILLING_SMTP_HOST`, `BILLING_SMTP_PORT`, `BILLING_SMTP_USER`, `BILLING_SMTP_USE_TLS`, `BILLING_EMAIL_FROM`, and the `EXTRACTION_PORTAL_BILLING_SMTP_PASSWORD` secret. Put the non-secret SMTP values and `INVITATION_EMAIL_ENABLED` in `.env`, and override them in `.env.staging` or `.env.prod` when an environment needs different values. Set `INVITATION_EMAIL_ENABLED=true` and redeploy the backend to enable delivery on Cloud Run. Keep the SMTP password in Secret Manager. When delivery is disabled or fails in a deployed environment, the invitation is saved and admins see a failure message with a **Resend** action. In local development, invitations are captured and the link is shown to the inviting admin.

## Plaid cards and the unification pipeline

Users can link several Plaid cards. Migration `006_multi_plaid_cards` keeps existing connections and gives each a `card_id`. In production the portal writes each card's access token to Secret Manager as `PLAID_CARD_TOKEN__ORG_{organization_id}__CARD_{card_id}`, labeled `kind=plaid-card-token` and `org_id={organization_id}`. Sync is off in dev and staging because they share the GCP project. `PLAID_SECRET_SYNC_ENABLED` can override this.

Before deploying, grant the production portal service account these permissions. Without them, cards are saved but not synced, and disconnecting a card or removing a user who has cards fails. `secrets.create` is checked on the project and cannot be limited by prefix.

```bash
PROJECT=auspicious-silo-492102-j6
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
MEMBER=serviceAccount:extraction-portal-run@$PROJECT.iam.gserviceaccount.com

gcloud iam roles create plaidCardSecretCreator --project="$PROJECT" \
  --permissions=secretmanager.secrets.create
gcloud iam roles create plaidCardSecretWriter --project="$PROJECT" \
  --permissions=secretmanager.versions.add,secretmanager.secrets.delete

gcloud projects add-iam-policy-binding "$PROJECT" --member="$MEMBER" \
  --role="projects/$PROJECT/roles/plaidCardSecretCreator" --condition=None
gcloud projects add-iam-policy-binding "$PROJECT" --member="$MEMBER" \
  --role="projects/$PROJECT/roles/plaidCardSecretWriter" \
  --condition="title=plaid-card-secrets,expression=resource.name.startsWith('projects/$NUMBER/secrets/PLAID_CARD_TOKEN__')"
```

These roles grant no read access. If the service account holds `roles/secretmanager.secretAccessor` on the whole project, that broader grant still lets it read card secrets; prefer per-secret bindings for the portal's own secrets.

Rollout order:

1. Grant the permissions above.
2. Confirm the portal and the pipeline use the same Plaid client ID and environment.
3. Deploy the unification pipeline's multi-card support.
4. Deploy the portal backend, then the frontend.
5. Open **Connections** or start unification from the portal to sync existing cards. `plaid_credentials.pipeline_synced_at` is empty for cards still waiting to sync.

## CRM integration

Each organization has its own CRM token, stored encrypted in the portal database's `crm_credentials` table using the existing `EXTRACTION_PORTAL_FERNET_KEY`. In production, this encryption key comes from Google Cloud Secret Manager.

After applying the database migrations, an Ergonosis admin opens **Ergonosis Admin**, selects an organization, and can:

- Set up a CRM and save, replace, or remove that organization's token in **Integrations** under **CRM integration**.
- Assign organization admins in **Organization admins**. Existing users are regular members until an Ergonosis admin assigns this role.

Organization admins can also save, replace, or remove their own organization's token in **Organization Admin** under **Integrations** → **CRM integration**. Existing CRM connections without a saved token require an admin to enter one. Saving a token requires completed billing or a free account.

Each CRM provider implements `CrmProviderFactory` in `src/api/crm/factory.py`, which creates its contact client and its `CrmTokenVerifier`. Register new providers in `src/api/crm/container.py`; both admin pages list registered providers automatically. The Wealthbox verifier checks the account through `/me` and confirms contact access with a one-contact `/contacts` request.

For local development, optionally seed Wealthbox settings and designate a user as an organization admin:

```powershell
uv run python -m scripts.seed_crm_settings --organization-id <id> --org-admin-email <email>
```

## Release order

Automated on `main` via GitHub Actions: (details omitted)

## Frontend (local)

```bash
bash deploy/build-portal-local.sh
# or: cd portal && bun install --frozen-lockfile && bun run build
bunx firebase-tools deploy --only hosting --project auspicious-silo-492102-j6
```

## Connection budget

`max instances × gunicorn workers × (DB_POOL_SIZE + DB_MAX_OVERFLOW)` must stay under the Cloud SQL connection limit (leave headroom for the migrate Job and overlapping revisions). Production defaults in `cloudrun.yaml` target a ~45/100 model.

## Verify after deploy

```bash
curl -sS "$PORTAL_URL/api/health"
curl -sS "$PORTAL_URL/api/ready"
```

Expect health `"status":"ok"` with `dev_login_enabled: false` in production. Confirm logout cannot resurrect a SID (session revocations), and Hosting `/api/**` still proxies to Cloud Run.

## Related

- `SECURITY.md` — sessions, secrets, tenancy, CSP
- Issue #61 — PR #58 follow-ups (revocation, Portal Entra, workflow/docs)
- Issue #56 / PR #57 — Firebase + Cloud SQL shared-state baseline
