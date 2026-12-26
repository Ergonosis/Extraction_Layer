from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from src.api.models import CrmSettings

WEALTHBOX_TOKEN = 'EXTRACTION_PORTAL_WEALTHBOX_ACCESS_TOKEN'
WEALTHBOX_ORG = 'EXTRACTION_PORTAL_WEALTHBOX_ORGANIZATION_ID'


class ServerCrmCredentialProvider:
    def __init__(self, db_session: Session, config: Mapping[str, Any]):
        self._db = db_session
        self._config = config

    def get_credentials(self, organization_id: int, provider: str) -> str | None:
        settings = (
            self._db.query(CrmSettings).filter_by(organization_id=organization_id, provider=provider).one_or_none()
        )
        if settings is None or settings.auth_type != 'personal_token':
            return None
        bound_org = str(self._config.get(WEALTHBOX_ORG) or '').strip()
        if (
            provider == 'wealthbox'
            and settings.credential_ref == WEALTHBOX_TOKEN
            and bound_org
            and bound_org == str(organization_id)
        ):
            token = str(self._config.get(WEALTHBOX_TOKEN) or '').strip()
            return token or None
        return None
