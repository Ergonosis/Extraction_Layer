from sqlalchemy.orm import Session

from src.api.crm.models import CrmError
from src.api.crypto import decrypt_token
from src.api.models import CrmCredential, CrmSettings


class DatabaseCrmCredentialProvider:
    def __init__(self, db_session: Session):
        self._db = db_session

    def _credential(self, organization_id: int, provider: str) -> CrmCredential | None:
        return (
            self._db.query(CrmCredential)
            .join(CrmSettings, CrmSettings.id == CrmCredential.crm_settings_id)
            .filter(
                CrmSettings.organization_id == organization_id,
                CrmSettings.provider == provider,
                CrmSettings.auth_type == 'personal_token',
            )
            .populate_existing()
            .one_or_none()
        )

    def has_credentials(self, organization_id: int, provider: str) -> bool:
        return self._credential(organization_id, provider) is not None

    def get_credentials(self, organization_id: int, provider: str) -> str | None:
        credential = self._credential(organization_id, provider)
        if credential is None:
            return None
        try:
            return decrypt_token(bytes(credential.access_token_enc))
        except Exception:
            raise CrmError(
                'CRM_CREDENTIALS_UNREADABLE',
                'The saved CRM token could not be read. Ask an administrator to save the token again.',
                503,
            ) from None
