"""Start the unification or auditing Cloud Run Job."""
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from enum import StrEnum
from http import HTTPStatus
from typing import Any, Literal, cast

import structlog
from flask import Blueprint, jsonify, session

from src.api.auth.decorators import login_required
from src.api.rate_limit import strict_mutation_limit
from src.env import env_config
from src.log_events import LogEvent
from src.logger import logger


class ErrorCode(StrEnum):
    INTERNAL_SERVER_ERR = 'INTERNAL_SERVER_ERR'
    PIPELINE_CONFIG_ERR = 'PIPELINE_CONFIG_ERR'
    PIPELINE_AUTH_ERR = 'PIPELINE_AUTH_ERR'
    PIPELINE_TIMEOUT_ERR = 'PIPELINE_TIMEOUT_ERR'
    PIPELINE_BUSY_ERR = 'PIPELINE_BUSY_ERR'
    PIPELINE_REQUEST_ERR = 'PIPELINE_REQUEST_ERR'
    PIPELINE_RESPONSE_ERR = 'PIPELINE_RESPONSE_ERR'


bp = Blueprint('pipeline', __name__)
_PIPELINE_JOB_ENV_KEYS: dict[str, Literal['ERG_UNIFICATION_JOB_NAME', 'ERG_AUDITING_JOB_NAME']] = {
    'unification': 'ERG_UNIFICATION_JOB_NAME',
    'auditing': 'ERG_AUDITING_JOB_NAME',
}


def _trigger_job(pipeline_name: str, job_name: str) -> tuple[dict[str, Any], int]:
    import google.auth
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import AuthorizedSession
    from requests.exceptions import HTTPError, RequestException, Timeout

    curr_user = str(session['user_id'])
    curr_org = str(session['organization_id'])

    gcp_project_id = env_config['GCP_PROJECT_ID']
    gcp_region = env_config['GCP_REGION']

    structlog.contextvars.bind_contextvars(job=job_name, pipeline_name=pipeline_name, user=curr_user, org=curr_org)

    base_url = f'https://run.googleapis.com/v2/projects/{gcp_project_id}/locations/{gcp_region}/jobs/{job_name}'

    try:
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        # Never retry a start request: a lost response can still have created an execution.
        with AuthorizedSession(credentials, max_refresh_attempts=0, refresh_timeout=5) as client:
            check = client.get(f'{base_url}/executions', params={'pageSize': 1}, timeout=5)
            check.raise_for_status()
            data = check.json()
            if not isinstance(data, dict):
                raise TypeError(f'Expect response type to be dict, but got {type(data)}')

            executions = data.get('executions', [])
            if not isinstance(executions, list):
                raise TypeError(f'Expect [executions] to be type list, but got {type(executions)}')

            if executions:
                latest = executions[0]
                if not isinstance(latest, dict):
                    raise TypeError(f'Expect execution item to be dict, but got {type(latest)}')
                if not latest.get('completionTime') or latest.get('runningCount', 0) > 0:
                    execution_name = latest.get('name')
                    if not isinstance(execution_name, str):
                        raise TypeError(f'Expect [name] to be type str, but got {type(execution_name)}')
                    return {
                        'error': ErrorCode.PIPELINE_BUSY_ERR,
                        'execution_id': execution_name.rsplit('/', 1)[-1],
                    }, 429

            response = client.post(f'{base_url}:run', json={}, timeout=5)
            response.raise_for_status()
            res = response.json()
            if not isinstance(res, dict):
                raise TypeError(f'Expect response type to be dict, but got {type(res)}')

            execution_name = (res.get('metadata') or {}).get('name') or res.get('name')
            if not isinstance(execution_name, str):
                raise TypeError(f'Expect execution [name] to be type str, but got {type(execution_name)}')
            execution_id = execution_name.rsplit('/', 1)[-1]
    except GoogleAuthError as exc:
        return {'error': ErrorCode.PIPELINE_AUTH_ERR, 'exc_info': exc}, 500
    except Timeout as exc:
        return {'error': ErrorCode.PIPELINE_TIMEOUT_ERR, 'exc_info': exc}, 500
    except HTTPError as exc:
        upstream_status_code = exc.response.status_code if exc.response is not None else None
        return {
            'error': ErrorCode.PIPELINE_REQUEST_ERR,
            'upstream_status_code': upstream_status_code,
            'exc_info': exc,
        }, 500
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        return {'error': ErrorCode.PIPELINE_RESPONSE_ERR, 'exc_info': exc}, 500
    except RequestException as exc:
        return {'error': ErrorCode.PIPELINE_REQUEST_ERR, 'exc_info': exc}, 500

    return {'execution_id': execution_id, 'pipeline_name': pipeline_name}, 202


@bp.post('/<pipeline_name>')
@strict_mutation_limit
@login_required
def pipeline_start(pipeline_name: str):
    if pipeline_name not in _PIPELINE_JOB_ENV_KEYS:
        return jsonify({'error': 'Invalid pipeline name'}), 400

    job_name = env_config[_PIPELINE_JOB_ENV_KEYS[pipeline_name]]
    if pipeline_name == 'unification':
        from src.api.plaid_bp.secret_store import sync_pending_cards

        sync_pending_cards(session['organization_id'])
    response, status_code = _trigger_job(pipeline_name, job_name)
    exc_info = cast(Exception, response.pop('exc_info', None))

    if status_code >= 500:
        logger.error(f'[{LogEvent.PIPELINE_RUN.name}] {response["error"]} {exc_info}', exc_info=exc_info, **response)
        response = {'error': HTTPStatus(500).phrase}
    elif status_code >= 400:
        logger.warning(f'[{LogEvent.PIPELINE_RUN.name}] {response["error"]} {exc_info}', exc_info=exc_info, **response)
    else:
        logger.info(f'[{LogEvent.PIPELINE_RUN.name}]', **response)

    return jsonify(response), status_code
