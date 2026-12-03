"""Protect camera configuration stored in MongoDB."""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.config import read_secret

FIELDS = {
    "cameras": ("stream_url", "username", "password"),
    "camera_streams": ("stream_url",),
}
_PREFIX = "fernet:v1:"


class CameraCredentialCipher:
    def __init__(self, key: str):
        self._cipher = Fernet(key.encode())

    @classmethod
    def configured(cls):
        key = read_secret("CAMERA_CREDENTIAL_KEY")
        return cls(key) if key else None

    def encrypt(self, value: str) -> str:
        return _PREFIX + self._cipher.encrypt(value.encode()).decode()

    @staticmethod
    def is_encrypted(value) -> bool:
        return isinstance(value, str) and value.startswith(_PREFIX)

    def decrypt(self, value: str) -> str:
        try:
            return self._cipher.decrypt(value[len(_PREFIX):].encode()).decode()
        except InvalidToken:
            raise RuntimeError("Camera configuration could not be decrypted with the configured key") from None
