from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings
from app.core.security import (
    CredentialCipher,
    DecryptionError,
    TokenError,
    WeakPasswordError,
    create_access_token,
    decode_access_token,
    hash_password,
    key_hint,
    password_needs_rehash,
    validate_password_strength,
    verify_password,
)
from tests.conftest import make_settings


# ----------------------------------------------------------------------------- passwords
def test_password_hash_roundtrip_and_salting():
    h1, h2 = hash_password("Correct-Horse-9-Battery"), hash_password("Correct-Horse-9-Battery")
    assert h1 != h2  # unique salt per hash
    assert h1.startswith("$argon2id$")
    assert verify_password("Correct-Horse-9-Battery", h1)
    assert not verify_password("wrong", h1)
    assert not verify_password("anything", "not-a-valid-hash")
    assert not password_needs_rehash(h1)


@pytest.mark.parametrize(
    "password",
    ["short1A!", "alllowercaseletters", "ALLUPPERCASELETTERS", "1234567890123456", "x" * 300],
)
def test_weak_passwords_rejected(password):
    with pytest.raises(WeakPasswordError):
        validate_password_strength(password)


def test_strong_password_accepted():
    validate_password_strength("Correct-Horse-9-Battery")


# ----------------------------------------------------------------------------- tokens
def test_token_roundtrip(settings: Settings):
    token = create_access_token(settings, 42)
    claims = decode_access_token(settings, token)
    assert claims.user_id == 42
    assert claims.expires_at > datetime.now(UTC)


def test_expired_token_rejected(settings: Settings):
    token = create_access_token(settings, 1, now=datetime.now(UTC) - timedelta(hours=3))
    with pytest.raises(TokenError):
        decode_access_token(settings, token)


def test_tampered_and_foreign_tokens_rejected(settings: Settings, tmp_path):
    good = create_access_token(settings, 1)
    head, payload, sig = good.split(".")
    with pytest.raises(TokenError):
        decode_access_token(settings, f"{head}.{payload}.{sig[:-2]}xx")
    other = make_settings(tmp_path, jwt_secret="other-" + "k" * 48)
    with pytest.raises(TokenError):
        decode_access_token(settings, create_access_token(other, 1))


def test_alg_none_token_rejected(settings: Settings):
    forged = jwt.encode(
        {"sub": "1", "exp": 9999999999, "iat": 1, "jti": "x", "typ": "access"}, key="", algorithm="none"
    )
    with pytest.raises(TokenError):
        decode_access_token(settings, forged)


def test_wrong_token_type_and_missing_claims_rejected(settings: Settings):
    secret = settings.jwt_secret.get_secret_value()
    now = int(datetime.now(UTC).timestamp())
    refresh = jwt.encode(
        {"sub": "1", "exp": now + 60, "iat": now, "jti": "x", "typ": "refresh"}, secret, algorithm="HS256"
    )
    with pytest.raises(TokenError):
        decode_access_token(settings, refresh)
    no_sub = jwt.encode({"exp": now + 60, "iat": now, "jti": "x", "typ": "access"}, secret, algorithm="HS256")
    with pytest.raises(TokenError):
        decode_access_token(settings, no_sub)


# ----------------------------------------------------------------------------- encryption
def test_cipher_roundtrip_and_ciphertext_is_not_plaintext():
    cipher = CredentialCipher(Fernet.generate_key().decode())
    token = cipher.encrypt("PKTESTKEY123456")
    assert "PKTESTKEY123456" not in token
    assert cipher.decrypt(token) == "PKTESTKEY123456"
    assert cipher.encrypt("same") != cipher.encrypt("same")  # random IV


def test_cipher_rejects_tampering_and_wrong_key():
    cipher = CredentialCipher(Fernet.generate_key().decode())
    token = cipher.encrypt("secret-value")
    with pytest.raises(DecryptionError):
        cipher.decrypt(token[:-4] + "AAAA")
    with pytest.raises(DecryptionError):
        CredentialCipher(Fernet.generate_key().decode()).decrypt(token)


def test_key_rotation_keeps_old_ciphertext_readable():
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    legacy = CredentialCipher(old).encrypt("rotating-secret")
    rotated_cipher = CredentialCipher(new, [old])
    assert rotated_cipher.decrypt(legacy) == "rotating-secret"
    upgraded = rotated_cipher.rotate(legacy)
    assert CredentialCipher(new).decrypt(upgraded) == "rotating-secret"  # now decryptable with new key alone


def test_key_hint_never_reveals_short_secrets():
    assert key_hint("PKABCDEFGHIJKLMNOPQR") == "****OPQR"
    assert key_hint("short") == "*****"
    assert "abc" not in key_hint("abcdefgh")


# ----------------------------------------------------------------------------- settings
def test_settings_require_strong_secrets(tmp_path):
    with pytest.raises(ValidationError, match="at least 32"):
        make_settings(tmp_path, jwt_secret="too-short")
    with pytest.raises(ValidationError, match="Fernet"):
        make_settings(tmp_path, encryption_key="not-a-fernet-key")
    with pytest.raises(ValidationError, match=r"explicit origins"):
        make_settings(tmp_path, cors_origins=["*"])


def test_settings_secret_repr_is_masked(settings: Settings):
    assert "jjjj" not in repr(settings)
    assert settings.live_trading_enabled is False  # hard safety gate defaults off


def test_csv_env_parsing(monkeypatch, tmp_path):
    monkeypatch.setenv("ALGO_CORS_ORIGINS", "http://a.example, http://b.example")
    monkeypatch.setenv("ALGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
    monkeypatch.setenv("ALGO_REDIS_URL", "")
    s = Settings(jwt_secret="z" * 40, encryption_key=Fernet.generate_key().decode())
    assert s.cors_origins == ["http://a.example", "http://b.example"]
    assert s.allowed_hosts == ["localhost", "127.0.0.1"]
    assert s.redis_url is None


def test_default_cors_origins_cover_the_dev_server_on_port_3000(monkeypatch):
    """`scripts/dev` serves the UI on http://localhost:3000; the API must accept that origin by default."""
    monkeypatch.delenv("ALGO_CORS_ORIGINS", raising=False)
    s = Settings(_env_file=None, jwt_secret="z" * 40, encryption_key=Fernet.generate_key().decode())
    assert "http://localhost:3000" in s.cors_origins and "http://127.0.0.1:3000" in s.cors_origins
    assert "*" not in s.cors_origins
