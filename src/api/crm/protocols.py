from typing import Protocol

from src.api.crm.models import CanonicalCrmContact, CrmAccount


class CrmContactClient(Protocol):
    provider_name: str

    def fetch_contacts(self) -> list[CanonicalCrmContact]: ...

    def fetch_account(self) -> CrmAccount: ...


class CrmCredentialProvider(Protocol):
    def get_credentials(self, organization_id: int, provider: str) -> str | None: ...
