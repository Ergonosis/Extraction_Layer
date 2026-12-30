from abc import ABC, abstractmethod

from src.api.crm.models import CrmError
from src.api.crm.protocols import CrmContactClient, CrmTokenVerifier


class CrmProviderFactory(ABC):
    """Creates the client and token verifier for one CRM provider."""

    provider: str
    label: str

    @abstractmethod
    def create_client(self, credentials: str) -> CrmContactClient: ...

    @abstractmethod
    def create_verifier(self, credentials: str) -> CrmTokenVerifier: ...


class CrmClientFactory:
    def __init__(self):
        self._providers: dict[str, CrmProviderFactory] = {}

    def register(self, provider: CrmProviderFactory) -> None:
        self._providers[provider.provider] = provider

    def _get(self, provider: str) -> CrmProviderFactory:
        entry = self._providers.get(provider)
        if entry is None:
            raise CrmError('CRM_UNKNOWN_PROVIDER', 'This CRM provider is not supported.', 400)
        return entry

    def create(self, provider: str, credentials: str) -> CrmContactClient:
        return self._get(provider).create_client(credentials)

    def create_verifier(self, provider: str, credentials: str) -> CrmTokenVerifier:
        return self._get(provider).create_verifier(credentials)

    def providers(self) -> list[dict[str, str]]:
        return [{'provider': provider, 'provider_label': entry.label} for provider, entry in self._providers.items()]

    def label(self, provider: str) -> str:
        entry = self._providers.get(provider)
        return entry.label if entry else provider
