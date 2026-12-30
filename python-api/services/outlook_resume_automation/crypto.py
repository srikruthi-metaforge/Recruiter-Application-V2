"""AES-256-GCM encryption service for MSAL token caches."""

import base64
import binascii
import os
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class TokenEncryptionError(Exception):
    """Raised when token encryption/decryption or key validation fails."""


class TokenEncryptionService:
    """Versioned AES-256-GCM encryption for sensitive OAuth token caches."""

    VERSION_PREFIX = "v1:"
    NONCE_BYTES = 12
    KEY_BYTES = 32

    def __init__(self, base64_key: str) -> None:
        self._key = self._validate_and_decode_key(base64_key)
        self._aesgcm = AESGCM(self._key)

    @classmethod
    def _validate_and_decode_key(cls, base64_key: str) -> bytes:
        if not isinstance(base64_key, str) or not base64_key.strip():
            raise TokenEncryptionError("OAUTH_TOKEN_ENCRYPTION_KEY is missing or empty.")
        try:
            raw = base64.b64decode(base64_key.strip(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TokenEncryptionError(
                "OAUTH_TOKEN_ENCRYPTION_KEY must be valid base64."
            ) from exc
        if len(raw) != cls.KEY_BYTES:
            raise TokenEncryptionError(
                f"OAUTH_TOKEN_ENCRYPTION_KEY must decode to exactly {cls.KEY_BYTES} bytes."
            )
        return raw

    def encrypt(
        self, plaintext: str, *, associated_data: Optional[bytes] = None
    ) -> str:
        """Encrypt plaintext string into 'v1:<urlsafe_base64(nonce + ciphertext + tag)>'."""
        if not isinstance(plaintext, str):
            raise TokenEncryptionError("Plaintext token payload must be a string.")
        nonce = os.urandom(self.NONCE_BYTES)
        ciphertext = self._aesgcm.encrypt(
            nonce, plaintext.encode("utf-8"), associated_data
        )
        encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{self.VERSION_PREFIX}{encoded}"

    def decrypt(
        self, token_blob: str, *, associated_data: Optional[bytes] = None
    ) -> str:
        """Verify version, GCM tag, and decrypt ciphertext back to plaintext."""
        if not isinstance(token_blob, str) or not token_blob.startswith(
            self.VERSION_PREFIX
        ):
            raise TokenEncryptionError("Unsupported or malformed ciphertext version.")
        payload_b64 = token_blob[len(self.VERSION_PREFIX) :]
        try:
            raw = base64.urlsafe_b64decode(payload_b64.encode("ascii"))
        except (binascii.Error, ValueError) as exc:
            raise TokenEncryptionError("Malformed encrypted token payload.") from exc

        # Minimum valid size: 12-byte nonce + 16-byte GCM tag
        if len(raw) < self.NONCE_BYTES + 16:
            raise TokenEncryptionError("Encrypted token payload is truncated.")

        nonce = raw[: self.NONCE_BYTES]
        ciphertext = raw[self.NONCE_BYTES :]
        try:
            plaintext_bytes = self._aesgcm.decrypt(nonce, ciphertext, associated_data)
        except InvalidTag as exc:
            raise TokenEncryptionError(
                "Token authentication tag verification failed."
            ) from exc

        try:
            return plaintext_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise TokenEncryptionError("Decrypted token payload is not valid UTF-8.") from exc
