from flask import current_app, jsonify, request, session

from src.api.auth.decorators import login_required
from src.api.crm.container import build_crm_service
from src.api.crm.models import CrmError
from src.api.crm.pull_service import CrmPullService
from src.api.crm_bp import bp
from src.api.rate_limit import mutation_limit


def _service() -> CrmPullService:
    builder = current_app.extensions.get('crm_service_builder', build_crm_service)
    return builder()


@bp.get('/status')
@login_required
def status():
    return jsonify(_service().status(int(session['organization_id'])))


@bp.get('/pulls')
@login_required
def pulls():
    try:
        page = int(request.args.get('page', '1'))
        per_page = int(request.args.get('per_page', '5'))
    except ValueError:
        return jsonify({'error': 'Invalid pagination.'}), 400
    if page < 1 or per_page < 1 or per_page > 100:
        return jsonify({'error': 'Invalid pagination.'}), 400
    provider = request.args.get('provider') or None
    return jsonify(_service().history(int(session['organization_id']), provider, page, per_page))


@bp.post('/pull')
@mutation_limit
@login_required
def pull():
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import require_commercial_access

    organization_id = int(session['organization_id'])
    user_id = int(session['user_id'])
    try:
        require_commercial_access(organization_id, user_id=user_id)
    except EntitlementError as exc:
        return jsonify({'error': exc.error_name, 'detail': exc.user_message}), 403

    provider = None
    if request.get_data():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({'error': 'Invalid request body.'}), 400
        provider = body.get('provider')
        if provider is not None and (not isinstance(provider, str) or not provider.strip()):
            return jsonify({'error': 'Invalid CRM provider.'}), 400

    try:
        return jsonify(_service().pull(organization_id, user_id, provider))
    except CrmError as exc:
        return jsonify({'error': exc.code, 'detail': exc.message}), exc.status
