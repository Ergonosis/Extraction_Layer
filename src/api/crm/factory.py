from collections.abc import Callable

from src.api.crm.models import CrmError
from src.api.crm.protocols import CrmContactClient


class CrmClientFactory:
    def __init__(self):
        self._clients: dict[str, tuple[str, Callable[[str], CrmContactClient]]] = {}

    def register(self, provider: str, label: str, builder: Callable[[str], CrmContactClient]) -> None:
        self._clients[provider] = (label, builder)

    def create(self, provider: str, credentials: str) -> CrmContactClient:
        entry = self._clients.get(provider)
        if entry is None:
            raise CrmError('CRM_UNKNOWN_PROVIDER', 'This CRM provider is not supported.', 400)
        return entry[1](credentials)

    def providers(self) -> list[dict[str, str]]:
        return [{'provider': provider, 'provider_label': entry[0]} for provider, entry in self._clients.items()]

    def label(self, provider: str) -> str:
        entry = self._clients.get(provider)
        return entry[0] if entry else provider
