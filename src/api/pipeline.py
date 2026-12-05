"""Start and monitor the shared unification/auditing workflow."""
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from enum import StrEnum
from http import HTTPMethod, HTTPStatus
from typing import Any, Literal, overload
from uuid import UUID

import structlog
from flask import Blueprint, jsonify, session

from src.api.auth.decorators import login_required
from src.api.rate_limit import query_limit, strict_mutation_limit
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
_STATES = {'STATE_UNSPECIFIED', 'ACTIVE', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'UNAVAILABLE', 'QUEUED'}
_STAGES = {'run_unification': 'unification', 'run_auditing': 'auditing'}


def _execution_summary(data: Any) -> dict[str, Any]:
    # Execution result/error payloads can contain pipeline data and must stay in GCP.
    if not isinstance(data, dict):
        raise TypeError(f'Expect response type to be dict, but got {type(data)}')
    state = data.get('state')
    if state not in _STATES:
        raise ValueError(f'Expect [state] in {_STATES}, but got {state}')
    name = data.get('name')
    if not isinstance(name, str):
        raise TypeError(f'Expect [name] to be type str, but got {type(name)}')
    execution_id = str(UUID(name.rsplit('/', 1)[-1]))
    status = data.get('status') or {}
    steps = status.get('currentSteps', [])
    stage = next((_STAGES[step['step']] for step in steps if step.get('step') in _STAGES), None)
    return {'execution_id': execution_id, 'state': state, 'stage': stage}


@overload
def _erg_full_pipeline_handler(method: Literal[HTTPMethod.POST]) -> tuple[dict[str, Any], int]: ...


@overload
def _erg_full_pipeline_handler(method: Literal[HTTPMethod.GET], execution_id: UUID) -> tuple[dict[str, Any], int]: ...


def _erg_full_pipeline_handler(method: HTTPMethod, execution_id: UUID | None = None) -> tuple[dict[str, Any], int]:
    import google.auth
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import AuthorizedSession
    from requests.exceptions import HTTPError, RequestException, Timeout

    curr_user = str(session['user_id'])
    curr_org = str(session['organization_id'])

    GCP_PROJECT_ID = env_config['GCP_PROJECT_ID']
    GCP_REGION = env_config['GCP_REGION']
    workflow = env_config['ERG_FULL_PIPELINE_WORKFLOW_NAME']

    structlog.contextvars.bind_contextvars(workflow=workflow, user=curr_user, org=curr_org)

    url = (
        f'https://workflowexecutions.googleapis.com/v1/projects/{GCP_PROJECT_ID}'
        f'/locations/{GCP_REGION}/workflows/{workflow}/executions'
    )
    if execution_id is not None:
        url += f'/{execution_id}'

    try:
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        # Never retry a start request: a lost response can still have created an execution.
        with AuthorizedSession(credentials, max_refresh_attempts=0, refresh_timeout=5) as client:
            body = None
            if method == HTTPMethod.POST:
                check = client.get(
                    url,
                    params={'filter': 'state="ACTIVE" OR state="QUEUED"', 'view': 'BASIC', 'pageSize': 1},
                    timeout=5,
                )
                check.raise_for_status()
                data = check.json()
                if not isinstance(data, dict):
                    raise ValueError(f'Expect response type to be dict, but got {type(data)}')

                executions = data.get('executions', [])
                if not isinstance(executions, list):
                    raise TypeError(f'Expect [executions] to be type list, but got {type(executions)}')

                if executions:
                    running = _execution_summary(executions[0])
                    if running['state'] in {'ACTIVE', 'QUEUED'}:
                        return {'error': ErrorCode.PIPELINE_BUSY_ERR, **running}, 429
                    raise ValueError(f'Expect execution state to be [ACTIVE] or [QUEUED], but got {running["state"]}')

                body = {  # Only for auditing
                    'labels': {'portal-user': curr_user, 'portal-organization': curr_org}
                }
            response = client.request(method, url, json=body, timeout=5)
            response.raise_for_status()
            summary = _execution_summary(response.json())
        if execution_id is not None and summary['execution_id'] != str(execution_id):
            raise ValueError('Unexpected workflow execution ID')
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

    return summary, 202 if method == HTTPMethod.POST else 200


@bp.post('')
@strict_mutation_limit
@login_required
def pipeline_start():
    structlog.contextvars.bind_contextvars(event=LogEvent.PIPELINE_RUN)

    response, status_code = _erg_full_pipeline_handler(HTTPMethod.POST)
    exc_info = response.pop('exc_info', None)

    if status_code >= 500:
        logger.error(None, exc_info=exc_info, **response)
        response = {'error': HTTPStatus(500).phrase}
    elif status_code >= 400:
        logger.warning(None, exc_info=exc_info, **response)
    else:
        logger.info(None, **response)

    return jsonify(response), status_code


@bp.get('/<uuid:execution_id>')
@query_limit
@login_required
def pipeline_status_query(execution_id: UUID):
    response, status_code = _erg_full_pipeline_handler(HTTPMethod.GET, execution_id)
    response.pop('exc_info', None)
    if status_code >= 500:
        return jsonify({'error': ErrorCode.INTERNAL_SERVER_ERR}), 500
    return jsonify(response), status_code
