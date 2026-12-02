"""Validate and store CSV inputs for the unification pipeline."""

import csv
import io
import json
import logging
from datetime import UTC, datetime

from flask import Blueprint, jsonify, request, session
from google.cloud import storage

from src.api.auth.decorators import login_required
from src.api.rate_limit import strict_mutation_limit
from src.env import env_config

# todo: use structured gcp log
# todo: verify return type
# todo: add manual trigger after successful upload: unification + auditing layer
# todo: error notification format @damir

bp = Blueprint('upload', __name__)
logger = logging.getLogger(__name__)

_GCS_BUCKET = 'ergonosis-data'
_CSV_TYPES = {
    'crm': ('crm/latest.csv', {'id', 'name'}),
    'bd-txn': ('bd/transactions.csv', {'transaction_id', 'account_id', 'amount', 'date'}),
    'bd-accts': ('bd/accounts.csv', {'account_id', 'account_name', 'account_type', 'relationship_id'}),
    'bd-hold': (
        'bd/holdings.csv',
        {'holding_id', 'account_id', 'security_name', 'quantity', 'market_value', 'as_of_date'},
    ),
}
""" To simplify logic before delivery, each CSV type currently shares one GCS path (that the Unification pipeline reads)."""

_GCS_TIMEOUT_SECONDS = 15


class UploadError(ValueError):
    """CSV validation error safe to return to the uploader."""


def _validate_csv(content: bytes, required_headers: set[str]) -> int:
    """Validate the CSV and return its nonblank data row count."""
    row_count = 0
    try:
        with io.StringIO(content.decode('utf-8-sig'), newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            headers = reader.fieldnames or []
            unique_headers = set(headers)
            if len(unique_headers) != len(headers):
                raise UploadError('CSV contains duplicate column names. Each column name must be unique.')

            missing = required_headers - unique_headers
            if missing:
                raise UploadError(f'CSV missing required columns: {", ".join(sorted(missing))}.')

            for row in reader:
                values = row.values()
                if None in row or None in values:
                    raise UploadError(f'CSV record ending on line {reader.line_num} does not match the header width.')
                if any(value.strip() for value in values):
                    row_count += 1
    except UnicodeDecodeError as exc:
        raise UploadError('CSV must be encoded as UTF-8.') from exc
    except csv.Error as exc:
        raise UploadError('Could not parse CSV.') from exc

    if not row_count:
        raise UploadError('CSV contains no data rows.')
    return row_count


def _store_csv(content: bytes, blob_path: str, *, csv_type: str, filename: str, caller_id: str, row_count: int) -> str:
    bucket = storage.Client().bucket(_GCS_BUCKET)  # pyright: ignore[reportUnknownMemberType]
    bucket.blob(blob_path).upload_from_string(  # pyright: ignore[reportUnknownMemberType]
        content, content_type='text/csv', timeout=_GCS_TIMEOUT_SECONDS
    )

    # SOC2 Compliance
    audit = {
        'uploaded_at': datetime.now(UTC).isoformat(),
        'caller_id': caller_id,
        'csv_type': csv_type,
        'original_filename': filename,
        'row_count': row_count,
    }
    audit_path = blob_path.removesuffix('.csv') + '_upload_log.json'
    try:
        bucket.blob(audit_path).upload_from_string(  # pyright: ignore[reportUnknownMemberType]
            json.dumps(audit), content_type='application/json', timeout=_GCS_TIMEOUT_SECONDS
        )
    except Exception:
        # The CSV is already stored; an audit failure does not undo it.
        logger.warning('upload.audit_write_failed caller_id=%s csv_type=%s', caller_id, csv_type)

    return f'gs://{_GCS_BUCKET}/{blob_path}'


@bp.post('')
@strict_mutation_limit
@login_required
def upload_csv():
    request.max_content_length = int(env_config['MAX_UPLOAD_BYTES'])
    upload = request.files.get('file')

    csv_type = request.args.get('type', '')
    caller_id = str(session['user_id'])

    if upload is None or not upload.filename:
        return jsonify({'error': "Form field 'file' is required."}), 400

    content = upload.read()
    if not content:
        return jsonify({'error': 'Uploaded file is empty.'}), 400

    csv_spec = _CSV_TYPES.get(csv_type)
    if csv_spec is None:
        return jsonify({'error': f'Choose a supported CSV type: {", ".join(_CSV_TYPES)}.'}), 400
    blob_path, required_headers = csv_spec

    try:
        row_count = _validate_csv(content, required_headers)
    except UploadError as exc:
        return jsonify({'error': str(exc)}), 400

    try:
        uri = _store_csv(
            content, blob_path, csv_type=csv_type, filename=upload.filename, caller_id=caller_id, row_count=row_count
        )
    except Exception:
        logger.error('upload.storage_write_failed caller_id=%s csv_type=%s', caller_id, csv_type)
        return jsonify({'error': 'Upload failed. Check server logs.'}), 500

    logger.info('upload.complete caller_id=%s csv_type=%s row_count=%s uri=%s', caller_id, csv_type, row_count, uri)
    return jsonify({'uri': uri, 'row_count': row_count})
