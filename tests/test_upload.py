"""Test the Portal upload route without writing to GCS."""

import io
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import MagicMock

import msgspec
import pytest
from flask.sessions import SecureCookieSessionInterface
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from src.api import upload
from src.api.app import create_app
from src.api.config import Config
from src.api.extensions import db
from src.env import env_config

type UploadClient = tuple[FlaskClient, MagicMock]

_CSRF = {'X-CSRF-Token': 'test-csrf'}
_VALIDATION_SPEC = upload._CsvSpec(blob_path='bd/transactions.csv', required_headers={'id', 'name'})
_BD_CONTENT = b'transaction_id,account_id,amount,date\n1,2,10,2026-01-01\n'


@pytest.mark.parametrize(('content', 'row_count'), [(b'id,name\n1,Example\n\n2,Other\n', 2), (b'id,name\n1,\n', 1)])
def test_validate_csv_returns_row_count(content: bytes, row_count: int) -> None:
    assert upload._validate_csv(content, _VALIDATION_SPEC) == row_count


@pytest.mark.parametrize(
    ('content', 'error_code'),
    [
        (b'id\n1\n', upload.ErrorCode.CSV_MISSING_COLUMN_ERR),
        (b'id,name,name\n1,Example,Other\n', upload.ErrorCode.CSV_DUPLICATE_COLUMN_ERR),
        (b'id,name\n1,Example\n2\n', upload.ErrorCode.CSV_ROW_WIDTH_ERR),
        (b'id,name\n1,Example,extra\n', upload.ErrorCode.CSV_ROW_WIDTH_ERR),
        (b'id,name\n', upload.ErrorCode.CSV_NO_DATA_ROWS_ERR),
        (b'\xff', upload.ErrorCode.CSV_DECODE_ERR),
        (b'id,name\n1,"Example\n', upload.ErrorCode.CSV_PARSE_ERR),
    ],
)
def test_validate_csv_rejects_invalid_content(content: bytes, error_code: upload.ErrorCode) -> None:
    with pytest.raises(upload.CsvValidationError) as exc_info:
        upload._validate_csv(content, _VALIDATION_SPEC)
    assert exc_info.value.error_code is error_code


@pytest.fixture
def upload_client(monkeypatch: pytest.MonkeyPatch) -> UploadClient:
    from google.cloud import storage as gcs_storage

    monkeypatch.setitem(env_config, 'FLASK_ENV', 'development')
    monkeypatch.setitem(env_config, 'ENABLE_DEV_LOGIN', False)
    monkeypatch.setitem(env_config, 'SESSION_BACKEND', 'sqlalchemy')

    class UploadConfig(Config):
        SECRET_KEY = 'test-signing-key'
        RATELIMIT_STORAGE_BACKEND = 'sqlalchemy'
        RATELIMIT_ENABLED = False
        SQLALCHEMY_DATABASE_URI = 'postgresql+psycopg://test@localhost/test'

    app = create_app(UploadConfig)
    # Keep the real route and security checks without using production session storage or GCS.
    app.session_interface = SecureCookieSessionInterface()
    monkeypatch.setattr(
        db.session, 'get', MagicMock(return_value=SimpleNamespace(organization_id=2, is_active=True, session_version=0))
    )
    monkeypatch.setattr('src.billing.hooks.require_commercial_access', lambda *a, **k: None)
    storage = MagicMock()
    monkeypatch.setattr(gcs_storage, 'Client', storage)
    return app.test_client(), storage


def _sign_in(client: FlaskClient) -> None:
    with client.session_transaction() as session:
        session.update(user_id=1, organization_id=2, csrf_token='test-csrf')


def _post(
    client: FlaskClient, content: bytes | None = _BD_CONTENT, csv_type: str = 'bd-txn', headers: dict[str, str] = _CSRF
) -> TestResponse:
    # None omits the multipart field; b'' sends a file with no content.
    data = {} if content is None else {'file': (io.BytesIO(content), 'data.csv')}
    return client.post('/api/upload', query_string={'type': csv_type}, data=data, headers=headers)


def test_upload_requires_login(upload_client: UploadClient) -> None:
    client, storage = upload_client
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf'
    assert _post(client).status_code == 401
    storage.assert_not_called()


def test_upload_requires_csrf(upload_client: UploadClient) -> None:
    client, storage = upload_client
    _sign_in(client)
    assert _post(client, headers={}).status_code == 403
    storage.assert_not_called()


def test_upload_blocks_without_commercial_access(upload_client: UploadClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.billing.entitlement import EntitlementError

    client, storage = upload_client

    def _deny(*_a, **_k):
        raise EntitlementError(2, reason='missing_plan_and_payment_method')

    monkeypatch.setattr('src.billing.hooks.require_commercial_access', _deny)
    _sign_in(client)
    response = _post(client)
    assert response.status_code == 403
    body = response.get_json()
    assert body['error'] == 'ENTITLEMENT_ERR'
    assert 'Payment plan and payment method' in body['detail']
    storage.assert_not_called()


@pytest.mark.parametrize(
    ('csv_type', 'content', 'path'),
    [
        (
            'bd-txn',
            b'\xef\xbb\xbftransaction_id,account_id,amount,date\r\n1,2,10,2026-01-01\r\n,,,\r\n',
            'bd/transactions.csv',
        ),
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
def test_upload_stores_csv_and_audit_metadata(
    upload_client: UploadClient, csv_type: str, content: bytes, path: str
) -> None:
    client, storage = upload_client
    bucket_name = env_config['GCS_BUCKET_NAME']
    bucket = storage.return_value.bucket.return_value
    bucket.name = bucket_name
    blob = bucket.blob
    blob.return_value.bucket = bucket
    blob.return_value.name = path
    _sign_in(client)
    response = _post(client, content=content, csv_type=csv_type)

    assert response.status_code == 200
    assert response.json == {'uri': f'gs://{bucket_name}/{path}', 'row_count': 1}
    storage.return_value.bucket.assert_called_once_with(bucket_name)
    assert [call.args[0] for call in blob.call_args_list] == [path, path.removesuffix('.csv') + '_upload_log.json']
    data, audit = blob.return_value.upload_from_string.call_args_list
    assert data.args == (content,)
    assert data.kwargs['content_type'] == 'text/csv'
    assert audit.kwargs['content_type'] == 'application/json'
    metadata = msgspec.json.decode(audit.args[0])
    assert metadata.pop('uploaded_at')
    assert metadata == {'user': '1', 'csv_type': csv_type, 'original_filename': 'data.csv', 'row_count': 1}


@pytest.mark.parametrize(
    ('content', 'csv_type', 'error_code'),
    [
        (None, 'bd-txn', upload.ErrorCode.MISSING_CSV_FILE_ERR),
        (b'', 'bd-txn', upload.ErrorCode.CSV_FILE_EMPTY_ERR),
        (b'id,name\n1,Example\n', 'invalid', upload.ErrorCode.UNSUPPORTED_CSV_TYPE),
        (b'id\n1\n', 'bd-txn', upload.ErrorCode.CSV_MISSING_COLUMN_ERR),
        (b'id,name\n1,Example\n', 'crm', upload.ErrorCode.UNSUPPORTED_CSV_TYPE),
    ],
)
def test_upload_rejects_invalid_request(
    upload_client: UploadClient, content: bytes | None, csv_type: str, error_code: upload.ErrorCode
) -> None:
    client, storage = upload_client
    _sign_in(client)
    response = _post(client, content=content, csv_type=csv_type)
    assert response.status_code == 400
    assert response.json == {'error': error_code.value}
    assert 'exc_info' not in response.json
    storage.assert_not_called()


def test_upload_rejects_oversized_payload(upload_client: UploadClient, monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_storage_failure_returns_500_without_audit(upload_client: UploadClient) -> None:
    client, storage = upload_client
    _sign_in(client)
    blob = storage.return_value.bucket.return_value.blob
    blob.return_value.upload_from_string.side_effect = RuntimeError('private details')

    response = _post(client)
    assert response.status_code == 500
    assert response.json == {'error': HTTPStatus(500).phrase}
    blob.assert_called_once_with('bd/transactions.csv')
