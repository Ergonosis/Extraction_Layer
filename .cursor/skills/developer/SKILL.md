---
name: developer
description: >-
  End-to-end Ergonosis Extraction Layer workflow from an approved plan: create
  GitHub issue unless the caller says it already exists, branch from main,
  implement, push, and open a draft PR to main. Stops before merge and
  production deploy. Use when the user says "Developer execute plan",
  "developer implement plan", "Developer create issue", or similar Developer
  commands after a plan exists, in the Extraction_Layer / Ergonosis portal
  repository.
---

# Developer — plan to pull request

Run this pipeline when the user invokes **Developer** against an approved / existing plan (for example “Developer execute plan”, “developer implement plan”).

Do **not** wait for step-by-step confirmation between stages unless a step fails or needs a secret/decision you do not have.

Stop after the draft pull request is open. The user merges to `main` and deploys production manually.

If the caller says the GitHub issue already exists (issue number, URL, or “issue already exists”), skip Step 1. Use that issue number `N`, follow the plan, and go into implementation starting at Step 2. Do not create a second issue.

## Preconditions

1. Workspace is `Extraction_Layer` (GitHub `Ergonosis/Extraction_Layer`), or the plan clearly targets this repo.
2. A concrete plan exists in the conversation or a `.cursor/plans/*.plan.md` file.
3. Follow existing user rules: git commit protocol, PR protocol, and **never stage, commit, or push** `.env`, `.env.*`, `**/.env`, or `**/.env.*` (including `.env.dev`, `.env.prod`, `.env.secret`, `.env.example`, `.env.secret.example`, `portal/.env.local`, zips, or backups). Keep local env files on disk.
4. Production app code is deployed only from `main` by the user. This skill never merges and never deploys.

## Pipeline (run in order)

### 1. Create GitHub issue from the plan

- `gh issue create --repo Ergonosis/Extraction_Layer` with a clear title from the plan.
- Issue body **must** carry the exact plan information:
  1. **Top:** a short summary (goal, scope, and acceptance).
  2. **Rest of the body:** the **full plan**, copied exactly — locked decisions, tradeoffs, file paths, implementation steps, out of scope, and verification. Do not paraphrase, shorten, or drop sections.
- If the plan is a `.cursor/plans/*.plan.md` file, include that file’s full markdown body. YAML frontmatter may be omitted; everything after it stays intact.
- If the plan exists only in the conversation, paste the full approved plan text from chat, not a rewrite.
- Use `--body-file` for the multi-line body.
- Add `enhancement` or `bug` as appropriate.
- Note the issue number `N`.

Skip this step when the caller says the issue already exists. Confirm the issue with `gh issue view N --repo Ergonosis/Extraction_Layer`, then continue at Step 2 and implement the plan. Do not recreate or rewrite the existing issue unless the caller asks.

### 2. Branch from `main` (must finish before any code edits)

```powershell
git checkout main
git pull origin main
git checkout -b issue-N-<short-kebab-slug>
git push -u origin HEAD
```

Use `issue-N-…` naming consistent with recent branches (e.g. `issue-71-billing-feature-gate`).

**Hard gate — do not start Step 3 until this step is fully done:**

1. Wait for the branch create + `git push -u` command(s) to finish successfully (exit code 0).
2. Verify locally: `git branch --show-current` equals `issue-N-…` and `git status -sb` shows tracking `origin/issue-N-…` (or equivalent up-to-date tracking).
3. Do **not** edit, create, or delete project files in parallel with Step 2. Do not call ApplyPatch / Write / StrReplace / formatters against the repo until the verification above passes.
4. If push fails, fix the branch/push first; never implement on `main` or an unverified branch.

If the branch already exists, reuse it. Still verify tracking before edits.

### 3. Implement the plan

- Only begin after Step 2’s hard gate passes.
- Implement exactly what the plan specifies; match existing code style (`ruff.toml`: line length 120, single quotes).
- Python API / jobs / tests live under `src/`, `scripts/`, `tests/`, `migrations/`. Use `uv`, not pip.
- Portal SPA lives under `portal/`. Use **bun**, not npm (`portal/package.json` enforces bun).
- Local Python commands need `APP_ENV=dev`. Pytest sets that itself.
- Do not expand scope beyond the plan.
- Do not run production Cloud SQL migrations. Do not apply Alembic upgrades against production.

**Local checks (run what the change touches):**

Python (`src/`, `scripts/`, `tests/`, `pyproject.toml`, `uv.lock`):

```powershell
uv lock --check
uv sync --frozen --all-extras --group dev
uv run --no-sync ruff check --quiet src scripts tests
uv run --no-sync python -m pytest
```

If `pyproject.toml` dependencies changed, update and commit `uv.lock`.

Portal (`portal/`, `firebase.json`):

```powershell
cd portal
bun install --frozen-lockfile
bun run build
```

`bun run build` runs `tsc -b && vite build`. Do not use `npx tsc --noEmit` as the portal check.

Local portal DB, when a change needs it: Docker `extraction-portal-postgres` on `localhost:5434`, database `portal`. Do not use ports `5432`/`5433`.

### 4. Commit and push

- Commit with a message that references `#N` and explains why.
- Never include env files or secrets.
- `git push origin HEAD` (or the feature branch name).

### 5. Open draft PR to `main`, then stop

- **Always** create the PR as a draft: `gh pr create --draft --base main`.
- Never open a ready-for-review PR. Never convert a draft PR to ready unless the user explicitly asks.
- Create PR to `main` with Summary + Test plan; include `Closes #N`.
- Use `--body-file` for the multi-line body.
- Do **not** merge the PR.
- Do **not** `gh pr merge`.
- Do **not** check out `main` to ship.
- Do **not** close the issue.
- Do **not** deploy Firebase Hosting, Cloud Run, or Cloud SQL.
- Do **not** run `deploy/migrate-portal-database.sh` or any production migrate Job.

Leave merge to `main`, production migrations, and production deploy for the user.

### 6. Report back

Return: issue URL, draft PR URL, branch name, local check results, and a clear note that the PR is a draft and that merge and production deploy were left for the user.

## Partial invocations

| User says                                                | Do                                                                                                                |
| -------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Developer execute / implement plan                       | Steps 1–5, then stop before merge. Open the PR as a draft                                                         |
| Developer execute / implement plan, issue already exists | Skip Step 1. Use the given issue number, follow the plan, implement from Step 2, open a draft PR                  |
| Developer implement only                                 | Steps 2–4 (issue may already exist — use it). Open a draft PR unless the user asked not to                        |
| Developer create issue                                   | Step 1 only (summary at top, full plan in the rest of the body). Skip if the caller says the issue already exists |
| Developer ship / MR merge deploy                         | Do not merge or deploy. Tell the user those steps are manual for Extraction Layer                                 |

If the caller says the issue already exists, skip step 1 and use that number. If the branch already exists, reuse it. Always open PRs as drafts.

## Repo facts this skill must respect

- GitHub: `https://github.com/Ergonosis/Extraction_Layer`
- Default branch: `main`
- Production frontend: Firebase Hosting site `ergonosis-extraction-portal` (`portal/dist`), deployed by `.github/workflows/deploy-portal-frontend.yaml` after the user merges to `main`
- Production API: Cloud Run service `extraction-portal`, deployed by `.github/workflows/deploy-portal-backend.yaml` after the user merges to `main`
- Quality gates on PRs: `.github/workflows/python-quality-gates.yaml` (`uv lock --check`, ruff, pytest)
- Health after a user deploy: `https://portal.ergonosis.tech/api/health` and `/api/ready`
- Schema: Alembic under `migrations/versions`. Production migrate Job exists (`deploy/migrate-portal-database.sh`) but is **not** run by this skill
- Secrets: gitignored `.env.secret` locally; GCP Secret Manager in production. Never commit env files

## PowerShell notes

- Prefer `;` over `&&` when chaining in PowerShell.
- Prefer `--body-file` for multi-line `gh` issue/PR bodies.
- Always pass `--draft` to `gh pr create`.
- Use forward-slash paths in skill instructions (`portal/`, `src/api/`).
