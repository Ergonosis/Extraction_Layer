from typing import Protocol

from src.api.crm.models import CanonicalCrmContact, CrmAccount, CrmVerification


class CrmContactClient(Protocol):
    provider_name: str

    def fetch_contacts(self) -> list[CanonicalCrmContact]: ...

    def fetch_account(self) -> CrmAccount: ...


class CrmTokenVerifier(Protocol):
    def verify(self) -> CrmVerification:
        """Confirm the token is valid and can read contacts, and identify its CRM account."""
        ...


class CrmCredentialProvider(Protocol):
    def get_credentials(self, organization_id: int, provider: str) -> str | None: ...
