# Data Aggregation Unifying Layer

A centralized interface for pulling financial and communication data from two sources:

- **Plaid** — bank account transactions via a Flask-based OAuth flow and a script exporter.
- **Microsoft Graph API** — email data from Microsoft 365 mailboxes via client credentials authentication.

All data is normalized and persisted as local JSON for downstream processing and auditing.

---

## Project Structure

```text
Data-Extraction-Layer/
├── README.md
├── pyproject.toml                # Project and direct dependency declarations
├── uv.lock                       # Reproducible complete dependency graph
├── src/
│   ├── api/                      # Portal Flask API
│   ├── plaid/                    # Plaid app, extractor, and manual export entrypoint
│   └── microsoft/                # Microsoft Graph client and example
├── tests/
│   ├── test_*.py                 # Default unit test suite
│   └── integration/              # Service-backed verification modules
├── scripts/                      # Operational commands
└── migrations/                   # Flask-Migrate / Alembic migrations
```

The tracked root `.env` contains shared non-secret defaults.
`.env.dev` holds local development settings; `.env.staging` holds cloud staging settings
and staging deploy configs; `.env.prod` holds cloud
production settings and prod deploy configs. Keep local credentials in the gitignored `.env.secret`.
Configuration precedence is process environment, `.env.secret`, `.env.<APP_ENV>`, then `.env`;
missing files are skipped and existing values are never overwritten. Python requires
`FLASK_ENV=production|development` and `APP_ENV=dev|staging|prod` (selecting `.env.<APP_ENV>`).
The API image sets `FLASK_ENV=production` and bundles `.env`, `.env.staging`, and `.env.prod`
(excluding `.env.dev`). Vite reads only the shared `.env`. GHA reads `.env` and `.env.<app_env>`. `GCP_PROJECT_ID` lives
in the shared `.env`. Production secrets are injected into environment variables
by the `secretKeyRef` bindings in `infra/portal/cloudrun.yaml`; application code
calls Secret Manager only to sync per-card Plaid tokens. Stripe and SMTP secret bindings are configured
and have been tested. `STRIPE_ENABLED` controls Stripe integration. `STRIPE_ENV` independently selects
`sandbox` in `.env.dev` or `production` in `.env.prod`; Secret Key, Webhook Secret,
and Publishable Key are read from the matching `EXTRACTION_PORTAL_STRIPE_SANDBOX_*`
or `EXTRACTION_PORTAL_STRIPE_PRODUCTION_*` variables. Store Secret Key and Webhook
Secret in `.env.secret` locally and Secret Manager on GCP; Publishable Key stays
in ordinary environment configuration.
`BILLING_EMAIL_ENABLED` controls SMTP email delivery. `INVITATION_EMAIL_ENABLED` separately controls
organization invitation emails, which use the same SMTP settings.
Set the non-secret SMTP values and `INVITATION_EMAIL_ENABLED` in `.env` (override in `.env.staging`
or `.env.prod` when needed). Set valid credentials in Secret Manager before enabling either feature.

For local commands below, set `export FLASK_ENV=development APP_ENV=dev` in your shell first.
Pytest sets `FLASK_ENV=development` itself before importing the application.

---

## Quick Start

### Prerequisites

- Python 3.15
- [uv](https://docs.astral.sh/uv/)
- **Plaid**: Client ID and Secret from the [Plaid Dashboard](https://dashboard.plaid.com)
- **Microsoft** _(optional)_: Azure App Registration with `Mail.Read` application permission granted by a tenant admin

### Install dependencies

```bash
uv sync --locked
```

`uv` creates `.venv` and installs the exact versions recorded in `uv.lock`.

---

## Plaid Integration

### Environment Variables

Add the relevant Plaid env variables to `.env.secret` according to `.env.secret.example` for local dev.

### Architecture

| File                                | Responsibility                                                                 |
| ----------------------------------- | ------------------------------------------------------------------------------ |
| `src/plaid/apps.py`                 | Flask server, Plaid Link token lifecycle, token storage, `DataExporter` class  |
| `src/plaid/extractors/plaid_ext.py` | Plaid API wrapper: paginated transaction fetch, account filtering, JSON output |
| `src/plaid/run_script.py`           | Standalone entry point for date-range exports                                  |
| `records/`                          | Persisted output: `tokens.json`, `items.json`, export files                    |

### Runtime Flow

1. Start the Flask app and open `http://localhost:18080`.
2. Click **Connect Bank** — the frontend requests a `link_token` from `POST /api/create_link_token`.
3. Plaid Link returns a `public_token` after the user authenticates.
4. The frontend sends the `public_token` to `POST /api/exchange_public_token`.
5. The backend exchanges it for a permanent `access_token`, saves credentials and institution metadata, and automatically triggers a full historical export.
6. Subsequent exports are run on demand via `run_script.py`.

### Running the Plaid connect app

```bash
uv run python -m src.plaid.apps
```

Open `http://localhost:18080` and connect an institution.

### Running a manual date-range export

Call `run_data_export()` in `run_script.py` with your desired parameters and run:

```bash
uv run python -m src.plaid.run_script
```

**Available parameters:**

| Parameter        | Type        | Description                                  |
| ---------------- | ----------- | -------------------------------------------- |
| `start_date`     | `date`      | Export start date                            |
| `end_date`       | `date`      | Export end date (defaults to today)          |
| `bank_filter`    | `str`       | Filter by institution name or item ID        |
| `account_filter` | `list[str]` | Filter by account name, type, or mask        |
| `output_dir`     | `str`       | Output directory (defaults to `RECORDS_DIR`) |

### Output Files

All files are written to `records/` by default (configurable via `RECORDS_DIR`):

| File                                    | Description                                                                            |
| --------------------------------------- | -------------------------------------------------------------------------------------- |
| `tokens.json`                           | `item_id` → `access_token` mapping                                                     |
| `items.json`                            | Linked institution metadata                                                            |
| `range_<start>_to_<end>_<item_id>.json` | Transaction export — generated by both initial connect and manual `run_script.py` runs |

---

## Microsoft Graph Integration

Retrieves emails from a Microsoft 365 mailbox using **client credentials (service-to-service) authentication** — no user login or OAuth flow required. Authentication, token acquisition, pagination, and message normalization are all handled internally; the public interface is a single function call.

### Environment Variables

Add the Microsoft client/tenant IDs and email to `.env`, and the secret to `.env.secret`:

```env
EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID=your_azure_client_id
EXTRACTION_PORTAL_MSGRAPH_TENANT_ID=your_azure_tenant_id
USER_EMAIL=user@company.com

# .env.secret
EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET=your_azure_client_secret
```

### Architecture

| File                                     | Responsibility                                                                  |
| ---------------------------------------- | ------------------------------------------------------------------------------- |
| `src/microsoft/ms_graph_email_client.py` | `MicrosoftGraphEmailClient` class and `fetch_user_emails()` convenience wrapper |
| `src/microsoft/usage.py`                 | Minimal runnable example                                                        |

### Running the Microsoft module

```bash
uv run python -m src.microsoft.usage
```

### Usage

```python
from src.microsoft.ms_graph_email_client import fetch_user_emails
from src.env import load_env
import os

load_env()

emails = fetch_user_emails(
    client_id=os.environ["EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID"],
    client_secret=os.environ["EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET"],
    tenant_id=os.environ["EXTRACTION_PORTAL_MSGRAPH_TENANT_ID"],
    user_email=os.environ["USER_EMAIL"],
    start_datetime="2026-01-01T00:00:00Z",
    end_datetime="2026-02-28T23:59:59Z",
    strip_html=True,   # True → clean plain text | False → raw HTML
)

if emails:
    print(emails[0])
else:
    print("No emails found in the given date range.")
```

**`fetch_user_emails` parameters:**

| Parameter        | Type        | Required | Description                                                                                             |
| ---------------- | ----------- | -------- | ------------------------------------------------------------------------------------------------------- |
| `client_id`      | `str`       | Yes      | Azure App Registration client ID                                                                        |
| `client_secret`  | `str`       | Yes      | Azure app client secret                                                                                 |
| `tenant_id`      | `str`       | Yes      | Azure tenant ID                                                                                         |
| `user_email`     | `str`       | Yes      | Mailbox address to query                                                                                |
| `start_datetime` | `str`       | Yes      | ISO 8601 UTC start (e.g. `"2026-01-01T00:00:00Z"`)                                                      |
| `end_datetime`   | `str`       | Yes      | ISO 8601 UTC end                                                                                        |
| `strip_html`     | `bool`      | No       | `True` returns clean text, `False` returns raw HTML. Defaults to `True`                                 |
| `select_fields`  | `list[str]` | No       | Graph API fields to retrieve. Defaults to `subject`, `from`, `toRecipients`, `receivedDateTime`, `body` |
| `page_size`      | `int`       | No       | Number of messages per page. Defaults to `50`                                                           |
| `max_pages`      | `int`       | No       | Maximum number of pages to fetch. Defaults to unlimited                                                 |

### Return Format

Each email is returned as a dictionary:

```python
{
    "subject": "...",
    "from": "sender@example.com",
    "to": ["recipient@example.com"],
    "received_datetime": "2026-01-15T10:30:00Z",
    "body": "...",
    "body_content_type": "text" | "html"
}
```

---

## Portal multi-organization tenancy

The React portal + Flask `src/api/` package use **shared-schema** tenancy (one Postgres / Cloud SQL database; every row tagged with `organization_id`). Microsoft Entra `tid` maps to an `organizations` row created by an Ergonosis admin, and new users join by email invitation; Plaid and Graph connections stay per-user inside that org. See **SECURITY.md → Multi-organization tenancy** for isolation rules, PostgreSQL shared-state notes, and GCP cost tiers. Verify with:

```bash
uv run python -m tests.integration.verify_portal_tenancy
```

## Deploy to GCP

Production deployment uses GitHub Actions with keyless GCP authentication and
an immutable Cloud Run image digest. Full runbook (workflows, migrate Job,
Firebase Hosting, Portal Entra app): **[docs/deploy-gcp.md](docs/deploy-gcp.md)**.

Use a **dedicated multi-tenant Entra app** for the Portal. Do not reuse or
modify the shared `Ergonosis_data_getter` job registration.

---

## Notes

- Use `PLAID_ENV=sandbox` for local development and testing; switch to `development` or `production` with matching credentials for live data.
- On Sandbox (demo and testing), Platypus Bank credentials are: username `user_good`, password `pass_good`, phone `1234`.
- The Microsoft module requires an Azure App Registration with the `Mail.Read` **application** permission (not delegated) granted by a tenant admin.
- Plaid's initial account connect automatically exports the full available transaction history.
- All exports are append-safe — each run generates a new timestamped file; no existing files are overwritten.
- Local commands load `.env.secret`, `.env.dev`, then `.env`; never commit credentials.

## Secret naming

Refer to [SECURITY.md — Secret naming](SECURITY.md#secret-naming).
