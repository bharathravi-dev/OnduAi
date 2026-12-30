"""Locks the API keys that an admin saves. Only the server's KEY_ENCRYPTION_SECRET opens them.

Every organisation and provider gets its own lock, so a row that is copied to another one cannot be opened there.
"""

import base64
import logging
import uuid

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

log = logging.getLogger("onduai.vault")


def _lock(secret: SecretStr, organisation_id: uuid.UUID, provider: str) -> Fernet:
    info = f"onduai provider key:{organisation_id}:{provider}".encode()
    made = HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(secret.get_secret_value().encode())
    return Fernet(base64.urlsafe_b64encode(made))


def lock_key(secret: SecretStr, organisation_id: uuid.UUID, provider: str, key: str) -> bytes:
    return _lock(secret, organisation_id, provider).encrypt(key.encode())


def open_key(secret: SecretStr, organisation_id: uuid.UUID, provider: str, locked: bytes) -> SecretStr | None:
    try:
        return SecretStr(_lock(secret, organisation_id, provider).decrypt(locked).decode())
    except InvalidToken:  # KEY_ENCRYPTION_SECRET was changed
        log.warning("the saved key for %s cannot be opened; save it again", provider)
        return None
