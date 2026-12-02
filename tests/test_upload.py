"""Test the Portal upload route without writing to GCS."""

import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask.sessions import SecureCookieSessionInterface
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from src.api import upload
from src.api.app import create_app
from src.api.config import Config
from src.api.extensions import db

type UploadClient = tuple[FlaskClient, MagicMock]

_CSRF = {'X-CSRF-Token': 'test-csrf'}


@pytest.fixture
def upload_client(monkeypatch: pytest.MonkeyPatch) -> UploadClient:
    class UploadConfig(Config):
        FLASK_ENV = 'development'
        SECRET_KEY = 'test-signing-key'
        ENABLE_DEV_LOGIN = False
        SESSION_BACKEND = 'sqlalchemy'
        RATELIMIT_STORAGE_BACKEND = 'sqlalchemy'
        RATELIMIT_ENABLED = False
        SQLALCHEMY_DATABASE_URI = 'postgresql+psycopg://test@localhost/test'

    app = create_app(UploadConfig)
    # Keep the real route and security checks without using production session storage or GCS.
    app.session_interface = SecureCookieSessionInterface()
    monkeypatch.setattr(db.session, 'get', MagicMock(return_value=SimpleNamespace(organization_id=2)))
    storage = MagicMock()
    monkeypatch.setattr(upload.storage, 'Client', storage)
    return app.test_client(), storage


def _sign_in(client: FlaskClient) -> None:
    with client.session_transaction() as session:
        session.update(user_id=1, organization_id=2, csrf_token='test-csrf')


def _post(
    client: FlaskClient,
    content: bytes | None = b'id,name\n1,Example\n',
    csv_type: str = 'crm',
    headers: dict[str, str] = _CSRF,
) -> TestResponse:
    # None omits the multipart field; b'' sends a file with no content.
    data = {} if content is None else {'file': (io.BytesIO(content), 'data.csv')}
    return client.post('/api/upload', query_string={'type': csv_type}, data=data, headers=headers)


def test_upload_requires_session_and_csrf(upload_client: UploadClient) -> None:
    client, storage = upload_client
    # Pass CSRF so the first request reaches the login check.
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf'
    assert _post(client).status_code == 401

    _sign_in(client)
    assert _post(client, headers={}).status_code == 403
    storage.assert_not_called()


@pytest.mark.parametrize(
    ('csv_type', 'content', 'path'),
    [
        ('crm', b'\xef\xbb\xbfid,name\r\n1,Example\r\n,\r\n', 'crm/latest.csv'),
        ('bd-txn', b'transaction_id,account_id,amount,date\n1,2,10,2026-01-01\n', 'bd/transactions.csv'),
        (
            'bd-accts',
            b'account_id,account_name,account_type,relationship_id\n1,Example,Brokerage,2\n',
            'bd/accounts.csv',
        ),
        (
            'bd-hold',
            b'holding_id,account_id,security_name,quantity,market_value,as_of_date\n1,2,Example,1,10,2026-01-01\n',
            'bd/holdings.csv',
        ),
    ],
)
def test_upload_preserves_canonical_paths_and_metadata_only_audit(
    upload_client: UploadClient, csv_type: str, content: bytes, path: str
) -> None:
    client, storage = upload_client
    bucket = storage.return_value.bucket.return_value
    bucket.name = 'ergonosis-data'
    blob = bucket.blob
    blob.return_value.bucket = bucket
    blob.return_value.name = path
    _sign_in(client)
    response = _post(client, content=content, csv_type=csv_type)

    assert response.status_code == 200
    assert response.json == {'uri': f'gs://ergonosis-data/{path}', 'row_count': 1}
    storage.return_value.bucket.assert_called_once_with('ergonosis-data')
    assert [call.args[0] for call in blob.call_args_list] == [path, path.removesuffix('.csv') + '_upload_log.json']
    data, audit = blob.return_value.upload_from_string.call_args_list
    assert data.args == (content,)
    assert data.kwargs['content_type'] == 'text/csv'
    assert audit.kwargs['content_type'] == 'application/json'
    metadata = json.loads(audit.args[0])
    assert metadata.pop('uploaded_at')
    assert metadata == {'caller_id': '1', 'csv_type': csv_type, 'original_filename': 'data.csv', 'row_count': 1}


@pytest.mark.parametrize(
    ('content', 'csv_type', 'detail'),
    [
        (None, 'crm', "Form field 'file' is required."),
        (b'', 'crm', 'Uploaded file is empty.'),
        (b'id,name\n1,Example\n', 'invalid', 'Choose a supported CSV type:'),
        (b'\xff', 'crm', 'CSV must be encoded as UTF-8.'),
        (b'id,private header\n1,Example\n', 'crm', 'CSV missing required columns: name.'),
        (b'id,name,name\n1,Example,Other\n', 'crm', 'CSV contains duplicate column names.'),
        (b'id,name,private header,private header\n1,Example,a,b\n', 'crm', 'CSV contains duplicate column names.'),
        (b'id,name\n1\n', 'crm', 'does not match the header width.'),
        (b'id,name\n1,Example,extra\n', 'crm', 'does not match the header width.'),
        (b'id,name\n1,"Example\n', 'crm', 'Could not parse CSV.'),
        (b'id,name\n,\n', 'crm', 'CSV contains no data rows.'),
    ],
)
def test_invalid_upload_does_not_write(
    upload_client: UploadClient, content: bytes | None, csv_type: str, detail: str
) -> None:
    client, storage = upload_client
    _sign_in(client)
    response = _post(client, content=content, csv_type=csv_type)
    assert response.status_code == 400
    error = response.json['error']
    assert response.json == {'error': error}
    assert detail in error
    assert 'private header' not in error
    storage.assert_not_called()


def test_oversized_upload_is_rejected_before_storage(
    upload_client: UploadClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, storage = upload_client
    _sign_in(client)
    # Exercise the request limit without creating a production-sized payload.
    monkeypatch.setitem(upload.env_config, 'MAX_UPLOAD_BYTES', '1024')
    assert _post(client, content=b'x' * 2048).status_code == 413
    storage.assert_not_called()


def test_audit_failure_does_not_fail_upload(upload_client: UploadClient) -> None:
    client, storage = upload_client
    _sign_in(client)
    write = storage.return_value.bucket.return_value.blob.return_value.upload_from_string
    # Only the second write (the audit record) fails.
    write.side_effect = [None, RuntimeError('audit write failed')]

    assert _post(client).status_code == 200
    assert write.call_count == 2


def test_storage_failure_does_not_write_audit(upload_client: UploadClient) -> None:
    client, storage = upload_client
    _sign_in(client)
    blob = storage.return_value.bucket.return_value.blob
    blob.return_value.upload_from_string.side_effect = RuntimeError('private details')

    response = _post(client)
    assert response.status_code == 500
    assert response.json == {'error': 'Upload failed. Check server logs.'}
    blob.assert_called_once_with('crm/latest.csv')
