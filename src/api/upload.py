"""Validate and store CSV inputs for the unification pipeline."""

import csv
import io
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from http import HTTPStatus
from typing import Any

import msgspec
import structlog
from flask import Blueprint, jsonify, request, session

from src.api.auth.decorators import login_required
from src.api.rate_limit import strict_mutation_limit
from src.env import env_config
from src.log_events import LogEvent
from src.logger import logger


class ErrorCode(StrEnum):
    CSV_DUPLICATE_COLUMN_ERR = 'CSV_DUPLICATE_COLUMN_ERR'
    CSV_MISSING_COLUMN_ERR = 'CSV_MISSING_COLUMN_ERR'
    CSV_ROW_WIDTH_ERR = 'CSV_ROW_WIDTH_ERR'
    CSV_NO_DATA_ROWS_ERR = 'CSV_NO_DATA_ROWS_ERR'
    CSV_DECODE_ERR = 'CSV_DECODE_ERR'
    CSV_PARSE_ERR = 'CSV_PARSE_ERR'
    MISSING_CSV_FILE_ERR = 'MISSING_CSV_FILE_ERR'
    CSV_FILE_EMPTY_ERR = 'CSV_FILE_EMPTY_ERR'
    UNSUPPORTED_CSV_TYPE = 'UNSUPPORTED_CSV_TYPE'
    INTERNAL_UPLOAD_ERR = 'INTERNAL_UPLOAD_ERR'
    CSV_UPLOAD_ERR = 'CSV_UPLOAD_ERR'
    AUDIT_UPLOAD_ERR = 'AUDIT_UPLOAD_ERR'


class CsvValidationError(ValueError):
    def __init__(self, error_code: ErrorCode) -> None:
        self.error_code = error_code
        super().__init__(error_code.value)


@dataclass
class _CsvSpec:
    blob_path: str
    required_headers: set[str]


bp = Blueprint('upload', __name__)


_GCS_TIMEOUT_SECONDS = 15
_CSV_TYPES: dict[str, _CsvSpec] = {
    'crm': _CsvSpec(blob_path='crm/latest.csv', required_headers={'id', 'name'}),
    'bd-txn': _CsvSpec(
        blob_path='bd/transactions.csv', required_headers={'transaction_id', 'account_id', 'amount', 'date'}
    ),
    'bd-accts': _CsvSpec(
        blob_path='bd/accounts.csv', required_headers={'account_id', 'account_name', 'account_type', 'relationship_id'}
    ),
    'bd-hold': _CsvSpec(
        blob_path='bd/holdings.csv',
        required_headers={'holding_id', 'account_id', 'security_name', 'quantity', 'market_value', 'as_of_date'},
    ),
}
"""To simplify logic before first iteration/delivery, each CSV type shares the same GCS path for now (that the Unification pipeline reads)."""


def _validate_csv(content: bytes, csv_spec: _CsvSpec) -> int:
    """Return the nonblank row count or raise CsvValidationError."""
    row_count = 0
    try:
        with io.StringIO(content.decode('utf-8-sig'), newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            headers = reader.fieldnames or []
            unique_headers = set(headers)
            if len(unique_headers) != len(headers):
                raise CsvValidationError(ErrorCode.CSV_DUPLICATE_COLUMN_ERR)

            missing = csv_spec.required_headers - unique_headers
            if missing:
                raise CsvValidationError(ErrorCode.CSV_MISSING_COLUMN_ERR)

            for row in reader:
                values = row.values()
                # DictReader uses a None key for extra fields and None values for missing fields.
                if None in row or None in values:
                    raise CsvValidationError(ErrorCode.CSV_ROW_WIDTH_ERR)
                if any(value.strip() for value in values):
                    row_count += 1
    except UnicodeDecodeError as exc:
        raise CsvValidationError(ErrorCode.CSV_DECODE_ERR) from exc
    except csv.Error as exc:
        raise CsvValidationError(ErrorCode.CSV_PARSE_ERR) from exc

    if not row_count:
        raise CsvValidationError(ErrorCode.CSV_NO_DATA_ROWS_ERR)
    return row_count


def _store_csv(content: bytes, blob_path: str, *, csv_type: str, filename: str, user: str, row_count: int) -> str:
    from google.cloud import storage

    bucket_name = env_config['GCS_BUCKET_NAME']
    bucket = storage.Client().bucket(bucket_name)  # pyright: ignore[reportUnknownMemberType]
    bucket.blob(blob_path).upload_from_string(  # pyright: ignore[reportUnknownMemberType]
        content, content_type='text/csv', timeout=_GCS_TIMEOUT_SECONDS
    )

    # SOC2 Compliance
    audit = {
        'uploaded_at': datetime.now(UTC).isoformat(),
        'user': user,
        'csv_type': csv_type,
        'original_filename': filename,
        'row_count': row_count,
    }
    audit_path = blob_path.removesuffix('.csv') + '_upload_log.json'
    try:
        bucket.blob(audit_path).upload_from_string(  # pyright: ignore[reportUnknownMemberType]
            msgspec.json.encode(audit), content_type='application/json', timeout=_GCS_TIMEOUT_SECONDS
        )
    except Exception as exc:
        # The CSV is already stored; an audit failure does not undo it.
        logger.exception(
            f'[{LogEvent.UPLOAD_CSV.name}] {ErrorCode.AUDIT_UPLOAD_ERR} {exc}', {'error': ErrorCode.AUDIT_UPLOAD_ERR}
        )

    return f'gs://{bucket_name}/{blob_path}'


def _upload_csv() -> tuple[dict[str, Any], int]:
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import require_commercial_access

    request.max_content_length = int(env_config['MAX_UPLOAD_BYTES'])
    upload = request.files.get('file')
    csv_type = request.args.get('type', '')

    curr_user = str(session['user_id'])
    curr_org = str(session['organization_id'])

    structlog.contextvars.bind_contextvars(csv_type=csv_type, user=curr_user, org=curr_org)

    try:
        require_commercial_access(int(session['organization_id']), user_id=int(session['user_id']))
    except EntitlementError as exc:
        return {'error': exc.error_name, 'detail': exc.user_message}, 403

    if upload is None or not upload.filename:
        return ({'error': ErrorCode.MISSING_CSV_FILE_ERR.value}), 400

    csv_spec = _CSV_TYPES.get(csv_type)
    if csv_spec is None:
        return ({'error': ErrorCode.UNSUPPORTED_CSV_TYPE.value}), 400
    structlog.contextvars.bind_contextvars(blob_path=csv_spec.blob_path)

    content = upload.read()
    if not content:
        return ({'error': ErrorCode.CSV_FILE_EMPTY_ERR.value}), 400

    try:
        row_count = _validate_csv(content, csv_spec)
    except CsvValidationError as exc:
        return {'error': exc.error_code.value, 'exc_info': exc}, 400

    try:
        uri = _store_csv(
            content,
            blob_path=csv_spec.blob_path,
            csv_type=csv_type,
            filename=upload.filename,
            user=curr_user,
            row_count=row_count,
        )
    except Exception as exc:
        return ({'error': ErrorCode.INTERNAL_UPLOAD_ERR.value, 'exc_info': exc}), 500

    return {'uri': uri, 'row_count': row_count}, 200


@bp.post('')
@strict_mutation_limit
@login_required
def upload_csv():
    response, status_code = _upload_csv()
    exc_info = response.pop('exc_info', None)

    if status_code >= 500:
        logger.error(
            event=f'[{LogEvent.UPLOAD_CSV.name}] {response["error"]} {exc_info}', exc_info=exc_info, **response
        )
        response = {'error': HTTPStatus(500).phrase}
    elif status_code >= 400:
        logger.warning(
            event=f'[{LogEvent.UPLOAD_CSV.name}] {response["error"]} {exc_info}', exc_info=exc_info, **response
        )
    else:
        logger.info(event=f'[{LogEvent.UPLOAD_CSV.name}]', **response)

    return jsonify(response), status_code
