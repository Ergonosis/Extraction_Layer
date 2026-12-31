"""Opening a session must not keep a database connection checked out."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from flask import Flask, session

from src.api.extensions import db
from src.api.models import PortalSession
from src.api.session_store import PortalSessionInterface


@pytest.fixture
def session_app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY='test-release-secret',
        SQLALCHEMY_DATABASE_URI='sqlite://',
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_KEY_PREFIX='portal:session:',
        SESSION_PERMANENT=True,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=1),
    )
    db.init_app(app)
    with app.app_context():
        db.create_all()
        interface = PortalSessionInterface(app)
        app.session_interface = interface
        seen = {}

        @app.get('/api/crm/setup')
        def probe():
            seen.update(user_id=session.get('user_id'), in_transaction=db.session().in_transaction())
            return ''

        yield SimpleNamespace(app=app, interface=interface, seen=seen)
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


def _open(session_app, sid: str) -> dict:
    app = session_app.app
    client = app.test_client()
    client.set_cookie(app.config['SESSION_COOKIE_NAME'], sid)
    assert client.get('/api/crm/setup').status_code == 200
    return session_app.seen


@pytest.mark.parametrize('state', ['valid', 'missing', 'revoked'])
def test_open_session_releases_database_transaction(session_app, state):
    interface = session_app.interface
    store_id = interface._get_store_id('sid')
    if state != 'missing':
        stored = interface.session_class(sid='sid')
        stored['user_id'] = 7
        interface._upsert_session(timedelta(hours=1), stored, store_id)
    if state == 'revoked':
        interface._revoke_session(store_id)
    assert not db.session().in_transaction()

    opened = _open(session_app, 'sid')

    assert opened['user_id'] == (7 if state == 'valid' else None)
    assert not opened['in_transaction']


def test_open_session_keeps_work_started_before_the_request(session_app):
    pending = PortalSession(session_id='pending', data=b'')
    db.session.add(pending)
    db.session.flush()

    assert _open(session_app, 'sid')['in_transaction']
    assert PortalSession.query.filter_by(session_id='pending').one_or_none() is pending
