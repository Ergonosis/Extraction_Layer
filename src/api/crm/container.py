from flask import current_app

from src.api.crm.credentials import ServerCrmCredentialProvider
from src.api.crm.factory import CrmClientFactory
from src.api.crm.pull_service import CrmPullService
from src.api.crm.wealthbox_client import WealthboxCrmClient
from src.api.extensions import db


def build_crm_service() -> CrmPullService:
    factory = CrmClientFactory()
    factory.register('wealthbox', 'Wealthbox', WealthboxCrmClient)
    return CrmPullService(factory, ServerCrmCredentialProvider(db.session, current_app.config), db.session)
