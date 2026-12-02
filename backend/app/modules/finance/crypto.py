"""Authenticated encryption for Finance-owned payout destination secrets (§8.5, §11.3)."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.hashing import canonical_json_hash

_NONCE_BYTES = 12
_KEY_BYTES = 32


class DestinationCryptoError(ValueError):
    """Raised when destination encryption/decryption key or ciphertext is invalid."""


@dataclass(frozen=True, slots=True)
class EncryptedDestinationSecret:
    """Encrypted recipient payload plus non-secret masked display and digest."""

    ciphertext: str
    key_id: str
    masked_descriptor: str
    destination_digest: str


def _aad(source_instance_id: UUID, project_id: UUID, payee_id: UUID) -> bytes:
    """Handle aad for Finance."""
    return f"workstream.finance.destination:v1:{source_instance_id}:{project_id}:{payee_id}".encode(
        "utf-8"
    )


def decode_aes256_key(encoded: str) -> bytes:
    """Decode a 32-byte base64url or hex symmetric encryption key."""
    cleaned = encoded.strip()
    if len(cleaned) == 64:
        try:
            raw = bytes.fromhex(cleaned)
        except ValueError:
            raw = b""
        if len(raw) == _KEY_BYTES:
            return raw
    padding = "=" * (-len(cleaned) % 4)
    try:
        raw = base64.urlsafe_b64decode(cleaned + padding)
    except Exception as exc:
        raise DestinationCryptoError("invalid destination encryption key") from exc
    if len(raw) != _KEY_BYTES:
        raise DestinationCryptoError("destination encryption key must be 32 bytes")
    return raw


def mask_recipient_code(recipient_code: str) -> str:
    """Return a non-secret masked descriptor preserving only prefix and final 4 chars."""
    stripped = recipient_code.strip()
    if len(stripped) <= 6:
        return "****"
    prefix = stripped[:4] if "_" in stripped[:5] else ""
    return f"{prefix}****{stripped[-4:]}"


def compute_destination_digest(
    *,
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    currency: str,
    recipient_code: str,
    provider_recipient_id: str | None = None,
    provider_integration_id: str | None = None,
) -> str:
    """Compute canonical SHA-256 digest binding recipient identity without exposing plaintext."""
    recipient_hash = "sha256:" + hashlib.sha256(recipient_code.encode("utf-8")).hexdigest()
    return canonical_json_hash(
        {
            "source_instance_id": str(source_instance_id),
            "project_id": str(project_id),
            "payee_id": str(payee_id),
            "currency": currency,
            "recipient_code_sha256": recipient_hash,
            "provider_recipient_id": provider_recipient_id,
            "provider_integration_id": provider_integration_id,
        }
    )


def encrypt_destination_recipient(
    *,
    recipient_code: str,
    currency: str,
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    key_id: str,
    key: bytes,
) -> EncryptedDestinationSecret:
    """Encrypt one Paystack recipient code bound by AAD to source/project/payee."""
    if len(key) != _KEY_BYTES:
        raise DestinationCryptoError("destination encryption key must be 32 bytes")
    if not recipient_code or not recipient_code.isascii() or len(recipient_code) > 128:
        raise DestinationCryptoError("invalid recipient code")
    nonce = os.urandom(_NONCE_BYTES)
    aad = _aad(source_instance_id, project_id, payee_id)
    ct = AESGCM(key).encrypt(nonce, recipient_code.encode("utf-8"), aad)
    encoded = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
    return EncryptedDestinationSecret(
        ciphertext=encoded,
        key_id=key_id,
        masked_descriptor=mask_recipient_code(recipient_code),
        destination_digest=compute_destination_digest(
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_id=payee_id,
            currency=currency,
            recipient_code=recipient_code,
        ),
    )


def decrypt_destination_recipient(
    *,
    ciphertext: str,
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    key: bytes,
) -> str:
    """Decrypt and authenticate one recipient code for its exact source/project/payee scope."""
    if len(key) != _KEY_BYTES:
        raise DestinationCryptoError("destination encryption key must be 32 bytes")
    try:
        raw = base64.urlsafe_b64decode(ciphertext.encode("ascii"))
    except Exception as exc:
        raise DestinationCryptoError("corrupt destination ciphertext") from exc
    if len(raw) <= _NONCE_BYTES + 16:
        raise DestinationCryptoError("corrupt destination ciphertext")
    nonce, body = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    aad = _aad(source_instance_id, project_id, payee_id)
    try:
        plaintext = AESGCM(key).decrypt(nonce, body, aad)
    except InvalidTag as exc:
        raise DestinationCryptoError("destination ciphertext authentication failed") from exc
    return plaintext.decode("utf-8")
