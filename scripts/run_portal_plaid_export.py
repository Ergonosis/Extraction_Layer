"""Run a real Plaid export for the local portal user and show the JSON file.

Prerequisites (repo root):
  - Postgres running; Redis only for the explicit Redis backend
  - `.env.dev` with ENABLE_DEV_LOGIN=true and Plaid sandbox settings
  - Root `.env.secret` with EXTRACTION_PORTAL_FERNET_KEY and the Plaid secret matching PLAID_ENV
  - You already connected Plaid in the portal as the local dev user
    (Connections → Connect → sandbox Link, e.g. user_good / pass_good)

Usage:
  uv run python -m scripts.run_portal_plaid_export
  uv run python -m scripts.run_portal_plaid_export --start-date 2024-01-01 --end-date 2024-12-31
  uv run python -m scripts.run_portal_plaid_export --window-days 30
  uv run python -m scripts.run_portal_plaid_export --card-id <card id>
  uv run python -m scripts.run_portal_plaid_export --open

Never prints access tokens.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import msgspec

REPO_ROOT = Path(__file__).resolve().parents[1]

# Resolve local files from the repo root
os.chdir(REPO_ROOT)


def _csrf(client) -> str:
    resp = client.get('/api/auth/csrf-token')
    if resp.status_code != 200:
        raise SystemExit(f'Could not get CSRF token: HTTP {resp.status_code}')
    return resp.get_json()['csrf_token']


def _preview_export(path: Path, *, max_tx: int) -> None:
    if not path.is_file():
        print(f'\nFile not found on disk: {path}')
        return

    data = msgspec.json.decode(path.read_bytes())
    accounts = data.get('accounts') or []
    transactions = data.get('transactions') or []
    item = data.get('item') or {}
    filters = data.get('filters') or {}

    print('\n========== Export preview ==========')
    print(f'File:         {path.resolve()}')
    print(f'Size:         {path.stat().st_size:,} bytes')
    print(f'Item id:      {item.get("item_id") or filters.get("item_id") or "(n/a)"}')
    print(f'Date filter:  {filters.get("start_date")} -> {filters.get("end_date")}')
    print(f'Accounts:     {len(accounts)}')
    print(f'Transactions: {len(transactions)} (total_transactions={data.get("total_transactions")})')

    if accounts:
        print('\nAccounts:')
        for acct in accounts[:8]:
            name = acct.get('name') or acct.get('official_name') or '(unnamed)'
            mask = acct.get('mask') or '????'
            subtype = acct.get('subtype') or acct.get('type') or ''
            print(f'  - {name} …{mask} ({subtype})')
        if len(accounts) > 8:
            print(f'  … and {len(accounts) - 8} more')

    if transactions:
        print(f'\nFirst {min(max_tx, len(transactions))} transactions:')
        for tx in transactions[:max_tx]:
            date = tx.get('date') or tx.get('authorized_date') or '?'
            name = tx.get('name') or tx.get('merchant_name') or '(no name)'
            amount = tx.get('amount')
            print(f'  {date}  {amount!s:>10}  {name}')
        if len(transactions) > max_tx:
            print(f'  … and {len(transactions) - max_tx} more')
    else:
        print('\nNo transactions in this file (try a wider date range).')

    print('====================================')
    print(f'\nOpen the full file with:\n  {path.resolve()}')


def _open_file(path: Path) -> None:
    if sys.platform.startswith('win'):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == 'darwin':
        subprocess.run(['open', str(path)], check=False)
    else:
        subprocess.run(['xdg-open', str(path)], check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description='Export Plaid data via the portal API for the local dev user.')
    parser.add_argument('--card-id', help='Plaid card ID (required when more than one card is linked)')
    parser.add_argument('--start-date', help='YYYY-MM-DD (optional)')
    parser.add_argument('--end-date', help='YYYY-MM-DD (optional)')
    parser.add_argument('--window-days', type=int, help='Pull the last N days (optional; alternative to start/end)')
    parser.add_argument(
        '--max-tx', type=int, default=15, help='How many transactions to print in the preview (default 15)'
    )
    parser.add_argument('--open', action='store_true', help='Open the export JSON in the system default app')
    args = parser.parse_args()

    from src.api.app import create_app
    from src.env import env_config

    app = create_app()
    if not env_config['ENABLE_DEV_LOGIN']:
        print(
            'ENABLE_DEV_LOGIN must be true in .env so this script can sign in as the local portal user.',
            file=sys.stderr,
        )
        return 1
    if not (app.config.get('EXTRACTION_PORTAL_PLAID_CLIENT_ID') and app.config.get('PLAID_SECRET')):
        print(
            'Set EXTRACTION_PORTAL_PLAID_CLIENT_ID and the matching EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET or EXTRACTION_PORTAL_PLAID_PRODUCTION_SECRET in .env.secret.',
            file=sys.stderr,
        )
        return 1
    if not app.config.get('EXTRACTION_PORTAL_FERNET_KEY'):
        print('Set EXTRACTION_PORTAL_FERNET_KEY in .env (required to decrypt the stored Plaid token).', file=sys.stderr)
        return 1

    client = app.test_client()

    print('Signing in as local dev user…')
    csrf = _csrf(client)
    login = client.post('/api/auth/dev-login', headers={'X-CSRF-Token': csrf})
    if login.status_code != 200:
        print(f'dev-login failed: HTTP {login.status_code} {login.get_json()}', file=sys.stderr)
        return 1

    listing = client.get('/api/integrations/')
    if listing.status_code != 200:
        listing = client.get('/api/integrations')
    if listing.status_code != 200:
        print(f'Could not list integrations: HTTP {listing.status_code}', file=sys.stderr)
        return 1

    integrations = (listing.get_json() or {}).get('integrations') or []
    plaid = next((row for row in integrations if row.get('provider') == 'plaid'), None)
    if plaid is None:
        print('No Plaid integration row found.', file=sys.stderr)
        return 1

    status = plaid.get('status')
    print(f'Plaid status: {status}  account={plaid.get("connected_account")!r}')
    if status not in ('connected', 'reauth_required'):
        print(
            '\nPlaid is not connected for the local dev user.\n'
            '1) Start the portal (Vite :5175) + Flask API\n'
            '2) Sign in with “Continue as local dev user”\n'
            '3) Connections → Plaid → Connect → sandbox Link\n'
            '4) Re-run this script\n',
            file=sys.stderr,
        )
        return 1

    cards = plaid.get('cards') or []
    if not args.card_id and len(cards) > 1:
        print('\nMore than one Plaid card is linked. Pass --card-id with one of:', file=sys.stderr)
        for card in cards:
            print(
                f'  {card["card_id"]}  {card.get("institution_name")}  {card.get("account_summary")}', file=sys.stderr
            )
        return 1

    body: dict = {}
    if args.card_id:
        body['card_id'] = args.card_id
    if args.window_days is not None:
        body['window_days'] = args.window_days
    if args.start_date:
        body['start_date'] = args.start_date
    if args.end_date:
        body['end_date'] = args.end_date

    print('Calling POST /api/plaid/export (real Plaid sandbox pull)…')
    csrf = _csrf(client)
    resp = client.post('/api/plaid/export', json=body or {}, headers={'X-CSRF-Token': csrf})
    payload = resp.get_json(silent=True) or {}
    if resp.status_code != 200:
        detail = msgspec.json.format(msgspec.json.encode(payload), indent=2).decode('utf-8')
        print(f'Export failed: HTTP {resp.status_code}\n{detail}', file=sys.stderr)
        if resp.status_code == 401:
            print('Hint: status may be reauth_required — reconnect Plaid in the portal.', file=sys.stderr)
        return 1

    filename = payload.get('filename') or 'plaid_export.json'
    item_id = payload.get('item_id')
    export_body = payload.get('export')
    print(f'Export OK. item_id={item_id}')
    print(f'API returned filename: {filename}')

    if not isinstance(export_body, dict):
        print('No export JSON body in response.', file=sys.stderr)
        return 1

    out_dir = REPO_ROOT / 'records'
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / Path(filename).name
    path.write_bytes(msgspec.json.format(msgspec.json.encode(export_body), indent=2))
    print(f'Wrote local copy: {path}')

    _preview_export(path, max_tx=args.max_tx)

    if args.open:
        print('\nOpening file…')
        _open_file(path)

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
