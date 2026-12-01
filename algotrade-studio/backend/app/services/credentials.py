"""Encrypted credential storage.

* Secrets are encrypted before they touch the database and are never returned by any
  API: callers only ever see `CredentialMeta` (provider, mode, masked hint, verification
  state).
* Paper and live credentials are separate rows (mode is part of the unique key).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.core.errors import AppError, NotFoundError
from app.core.security import CredentialCipher, DecryptionError, key_hint
from app.db import models
from app.db.base import utcnow
from app.db.session import Database
from app.marketdata.errors import InvalidProviderRequest, ProviderNotConfigured
from app.marketdata.registry import ProviderRegistry


@dataclass(frozen=True)
class CredentialSpec:
    provider: str
    modes: tuple[str, ...]
    requires_secret: bool
    description: str


@dataclass(frozen=True)
class CredentialMeta:
    provider: str
    mode: str
    label: str | None
    key_hint: str
    has_secret: bool
    last_verified_at: datetime | None
    last_verify_status: str | None
    last_verify_message: str | None
    updated_at: datetime
    warnings: tuple[str, ...] = ()


_WHITESPACE = re.compile(r"\s")


class CredentialService:
    def __init__(self, db: Database, cipher: CredentialCipher, registry: ProviderRegistry) -> None:
        self._db = db
        self._cipher = cipher
        self._registry = registry

    # ------------------------------------------------------------------ specs
    def specs(self) -> list[CredentialSpec]:
        specs = [
            CredentialSpec(r.key, r.modes, r.requires_secret, f"{r.capabilities.display_name} API key")
            for r in self._registry.all()
        ]
        # Used by the Telegram integration (Phase 6); stored the same encrypted way.
        specs.append(CredentialSpec("telegram", ("none",), False, "Telegram bot token"))
        return specs

    def _spec(self, provider: str, mode: str) -> CredentialSpec:
        spec = next((s for s in self.specs() if s.provider == provider), None)
        if spec is None:
            raise InvalidProviderRequest(f"Unknown credential provider {provider!r}")
        if mode not in spec.modes:
            raise InvalidProviderRequest(
                f"Invalid mode {mode!r} for {provider}; allowed: {', '.join(spec.modes)}"
            )
        return spec

    # ------------------------------------------------------------------ meta
    @staticmethod
    def _meta(row: models.ApiCredential, warnings: tuple[str, ...] = ()) -> CredentialMeta:
        return CredentialMeta(
            provider=row.provider,
            mode=row.mode,
            label=row.label,
            key_hint=row.key_hint,
            has_secret=row.api_secret_encrypted is not None,
            last_verified_at=row.last_verified_at,
            last_verify_status=row.last_verify_status,
            last_verify_message=row.last_verify_message,
            updated_at=row.updated_at,
            warnings=warnings,
        )

    def list(self, user_id: int) -> list[CredentialMeta]:
        with self._db.session_scope() as session:
            rows = session.scalars(
                select(models.ApiCredential)
                .where(models.ApiCredential.user_id == user_id)
                .order_by(models.ApiCredential.provider, models.ApiCredential.mode)
            ).all()
            return [self._meta(r) for r in rows]

    def get_meta(self, user_id: int, provider: str, mode: str) -> CredentialMeta | None:
        with self._db.session_scope() as session:
            row = self._row(session, user_id, provider, mode)
            return self._meta(row) if row else None

    @staticmethod
    def _row(session, user_id: int, provider: str, mode: str) -> models.ApiCredential | None:  # type: ignore[no-untyped-def]
        return session.scalar(
            select(models.ApiCredential).where(
                models.ApiCredential.user_id == user_id,
                models.ApiCredential.provider == provider,
                models.ApiCredential.mode == mode,
            )
        )

    # ------------------------------------------------------------------ write
    def upsert(
        self,
        user_id: int,
        provider: str,
        mode: str,
        api_key: str,
        api_secret: str | None,
        label: str | None = None,
    ) -> CredentialMeta:
        spec = self._spec(provider, mode)
        api_key = api_key.strip()
        api_secret = api_secret.strip() if api_secret else None
        if not 8 <= len(api_key) <= 200 or _WHITESPACE.search(api_key):
            raise InvalidProviderRequest("API key must be 8-200 characters with no whitespace")
        if spec.requires_secret:
            if not api_secret or not 8 <= len(api_secret) <= 200 or _WHITESPACE.search(api_secret):
                raise InvalidProviderRequest("API secret must be 8-200 characters with no whitespace")
        elif api_secret:
            raise InvalidProviderRequest(f"{provider} does not use an API secret")

        warnings = self._mode_warnings(provider, mode, api_key)
        with self._db.session_scope() as session:
            row = self._row(session, user_id, provider, mode)
            if row is None:
                row = models.ApiCredential(user_id=user_id, provider=provider, mode=mode)
                session.add(row)
            row.api_key_encrypted = self._cipher.encrypt(api_key)
            row.api_secret_encrypted = self._cipher.encrypt(api_secret) if api_secret else None
            row.key_hint = key_hint(api_key)
            row.label = (label or "").strip()[:80] or None
            # A changed credential is unverified until verified again.
            row.last_verified_at = None
            row.last_verify_status = None
            row.last_verify_message = None
            session.flush()
            return self._meta(row, tuple(warnings))

    @staticmethod
    def _mode_warnings(provider: str, mode: str, api_key: str) -> list[str]:
        """Heuristic only: Alpaca paper key IDs start with 'PK', live with 'AK'."""
        if provider != "alpaca":
            return []
        if mode == "paper" and api_key.upper().startswith("AK"):
            return ["This key looks like a LIVE Alpaca key (starts with 'AK') but is being saved as PAPER."]
        if mode == "live" and api_key.upper().startswith("PK"):
            return ["This key looks like a PAPER Alpaca key (starts with 'PK') but is being saved as LIVE."]
        return []

    def delete(self, user_id: int, provider: str, mode: str) -> None:
        self._spec(provider, mode)
        with self._db.session_scope() as session:
            row = self._row(session, user_id, provider, mode)
            if row is None:
                raise NotFoundError(f"No {provider} ({mode}) credential stored")
            session.delete(row)

    def record_verification(
        self, user_id: int, provider: str, mode: str, status: str, message: str | None
    ) -> None:
        with self._db.session_scope() as session:
            row = self._row(session, user_id, provider, mode)
            if row is not None:
                row.last_verified_at = utcnow()
                row.last_verify_status = status
                row.last_verify_message = (message or "")[:255] or None

    # ------------------------------------------------------------------ read secrets
    def get_secrets(self, user_id: int, provider: str, mode: str) -> tuple[str, str | None, datetime]:
        """Decrypted (key, secret, updated_at). Only for building provider clients."""
        with self._db.session_scope() as session:
            row = self._row(session, user_id, provider, mode)
            if row is None:
                raise ProviderNotConfigured(
                    f"No {provider} {mode} credentials saved. Add them under API Configuration."
                )
            try:
                key = self._cipher.decrypt(row.api_key_encrypted)
                secret = self._cipher.decrypt(row.api_secret_encrypted) if row.api_secret_encrypted else None
            except DecryptionError as exc:
                raise AppError(str(exc), code="credential_decrypt_failed", status_code=500) from exc
            return key, secret, row.updated_at
