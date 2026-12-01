"""Password hashing, access tokens and credential encryption.

* Passwords: Argon2id (argon2-cffi defaults), with transparent rehash on login.
* Tokens: short-lived signed JWTs (HS256) - access tokens only.
* Credentials: Fernet (AES-128-CBC + HMAC-SHA256). `MultiFernet` lets old keys keep
  decrypting after a key rotation while all new writes use the primary key.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import Settings

MIN_PASSWORD_LENGTH = 12
_ph = PasswordHasher()


# --------------------------------------------------------------------------- passwords
class WeakPasswordError(ValueError):
    pass


def validate_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if len(password) > 256:
        raise WeakPasswordError("Password must be at most 256 characters long")
    classes = sum(bool(re.search(p, password)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 3:
        raise WeakPasswordError("Password must mix at least three of: lowercase, uppercase, digits, symbols")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return _ph.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


# Verified against this when a username does not exist, so login timing does not
# reveal which usernames are registered.
DUMMY_PASSWORD_HASH = _ph.hash(secrets.token_urlsafe(16))


# --------------------------------------------------------------------------- tokens
class TokenError(Exception):
    pass


@dataclass(frozen=True)
class TokenClaims:
    user_id: int
    issued_at: datetime
    expires_at: datetime
    token_id: str


def create_access_token(settings: Settings, user_id: int, *, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
        "jti": secrets.token_urlsafe(12),
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)


def decode_access_token(settings: Settings, token: str) -> TokenClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],  # pinned: never trust the token's own `alg`
            options={"require": ["sub", "exp", "iat", "jti", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("Invalid or expired token") from exc
    if payload.get("typ") != "access":
        raise TokenError("Wrong token type")
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError) as exc:
        raise TokenError("Malformed token subject") from exc
    return TokenClaims(
        user_id=user_id,
        issued_at=datetime.fromtimestamp(payload["iat"], UTC),
        expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        token_id=payload["jti"],
    )


# --------------------------------------------------------------------------- encryption
class DecryptionError(Exception):
    pass


class CredentialCipher:
    """Encrypts/decrypts secrets at rest. Ciphertext is a url-safe text token."""

    def __init__(self, primary_key: str, previous_keys: list[str] | None = None) -> None:
        keys = [primary_key, *(previous_keys or [])]
        self._fernet = MultiFernet([Fernet(k.encode()) for k in keys])

    @classmethod
    def from_settings(cls, settings: Settings) -> CredentialCipher:
        return cls(settings.encryption_key.get_secret_value(), settings.encryption_key_previous)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:
            raise DecryptionError(
                "Stored credential cannot be decrypted with the configured encryption key(s). "
                "Was ALGO_ENCRYPTION_KEY changed without keeping the old key in "
                "ALGO_ENCRYPTION_KEY_PREVIOUS?"
            ) from exc

    def rotate(self, ciphertext: str) -> str:
        """Re-encrypt with the primary key."""
        return self._fernet.rotate(ciphertext.encode()).decode()


def key_hint(secret: str, visible: int = 4) -> str:
    """Masked identifier safe to display, e.g. '****WXYZ'. Never reveals short secrets."""
    if len(secret) <= visible * 2:
        return "*" * len(secret)
    return "*" * 4 + secret[-visible:]
