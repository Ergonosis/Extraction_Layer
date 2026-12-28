from dataclasses import dataclass, field


@dataclass
class CanonicalCrmContact:
    contact_id: str
    name: str
    contact_type: str
    source: str
    first_name: str | None = None
    last_name: str | None = None
    tags: list[str] = field(default_factory=list)
    email_addresses: list[str] = field(default_factory=list, repr=False)
    primary_phone: str | None = field(default=None, repr=False)
    household_name: str | None = None
    household_id: str | None = None
    household_role: str | None = None
    assigned_to: str | None = None
    client_since: str | None = None
    spending: float | None = None
    raw_file_ref: str | None = None


@dataclass
class CrmAccount:
    account_id: str
    account_name: str | None = None


@dataclass
class CrmVerification:
    account: CrmAccount


class CrmError(Exception):
    """An error whose message is safe to store and return to the user."""

    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
