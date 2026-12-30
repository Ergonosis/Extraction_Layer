from src.api.crm.factory import CrmProviderFactory
from src.api.crm.models import CrmError, CrmVerification
from src.api.crm.wealthbox_client import WealthboxCrmClient


class WealthboxTokenVerifier:
    def __init__(self, client: WealthboxCrmClient):
        self._client = client

    def verify(self) -> CrmVerification:
        try:
            account = self._client.fetch_account()
            self._client.check_contacts_access()
        except CrmError as exc:
            if exc.code == 'CRM_TIMEOUT':
                raise CrmError('CRM_TIMEOUT', 'Wealthbox took too long to verify the token. Try again.', 504) from None
            raise
        return CrmVerification(account=account)


class WealthboxProviderFactory(CrmProviderFactory):
    provider = 'wealthbox'
    label = 'Wealthbox'

    def create_client(self, credentials: str) -> WealthboxCrmClient:
        return WealthboxCrmClient(credentials)

    def create_verifier(self, credentials: str) -> WealthboxTokenVerifier:
        return WealthboxTokenVerifier(WealthboxCrmClient(credentials))
