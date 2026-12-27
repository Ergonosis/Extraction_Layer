from flask import current_app

from src.api.crm.credential_service import CrmCredentialService
from src.api.crm.credentials import DatabaseCrmCredentialProvider
from src.api.crm.factory import CrmClientFactory
from src.api.crm.pull_service import CrmPullService
from src.api.crm.wealthbox_client import WealthboxCrmClient
from src.api.extensions import db


def build_crm_factory() -> CrmClientFactory:
    factory = current_app.extensions.get('crm_factory')
    if factory is not None:
        return factory
    factory = CrmClientFactory()
    factory.register('wealthbox', 'Wealthbox', WealthboxCrmClient)
    return factory


def build_crm_service() -> CrmPullService:
    return CrmPullService(build_crm_factory(), DatabaseCrmCredentialProvider(db.session), db.session)


def build_crm_credential_service() -> CrmCredentialService:
    return CrmCredentialService(build_crm_factory(), db.session, build_crm_service())
