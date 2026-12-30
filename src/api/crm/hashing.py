import hashlib


def hash_pii(value: str) -> str:
    """SHA-256 of a stripped, lowercased string, matching Unification."""
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()
