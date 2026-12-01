"""API credential management. Secrets go in; only masked metadata ever comes out."""

from __future__ import annotations

from typing import Annotated, Any

import anyio.from_thread
from fastapi import APIRouter, Depends, Path, Request, Response

from app.api.deps import (
    CurrentUser,
    get_audit,
    get_credentials,
    get_providers,
    get_stream_service,
)
from app.api.schemas import CredentialOut, CredentialSpecOut, CredentialUpsert
from app.marketdata.errors import ProviderError, UnsupportedCapability
from app.marketdata.types import ProviderAccountInfo
from app.services.audit import AuditService
from app.services.credentials import CredentialMeta, CredentialService
from app.services.providers import ProviderManager
from app.services.stream_service import StreamService

router = APIRouter(prefix="/api/credentials", tags=["credentials"])

ProviderPath = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{1,31}$")]
ModePath = Annotated[str, Path(pattern=r"^(paper|live|none)$")]


def _out(meta: CredentialMeta) -> CredentialOut:
    return CredentialOut(
        provider=meta.provider,
        mode=meta.mode,
        label=meta.label,
        key_hint=meta.key_hint,
        has_secret=meta.has_secret,
        last_verified_at=meta.last_verified_at,
        last_verify_status=meta.last_verify_status,
        last_verify_message=meta.last_verify_message,
        updated_at=meta.updated_at,
        warnings=list(meta.warnings),
    )


@router.get("/specs", response_model=list[CredentialSpecOut])
def specs(
    user: CurrentUser, service: CredentialService = Depends(get_credentials)
) -> list[CredentialSpecOut]:
    return [
        CredentialSpecOut(
            provider=s.provider,
            modes=list(s.modes),
            requires_secret=s.requires_secret,
            description=s.description,
        )
        for s in service.specs()
    ]


@router.get("", response_model=list[CredentialOut])
def list_credentials(
    user: CurrentUser, service: CredentialService = Depends(get_credentials)
) -> list[CredentialOut]:
    return [_out(m) for m in service.list(user.id)]


@router.put("/{provider}/{mode}", response_model=CredentialOut)
def save_credential(
    provider: ProviderPath,
    mode: ModePath,
    body: CredentialUpsert,
    request: Request,
    user: CurrentUser,
    service: CredentialService = Depends(get_credentials),
    providers: ProviderManager = Depends(get_providers),
    streams: StreamService = Depends(get_stream_service),
    audit: AuditService = Depends(get_audit),
) -> CredentialOut:
    meta = service.upsert(
        user.id,
        provider,
        mode,
        body.api_key.get_secret_value(),
        body.api_secret.get_secret_value() if body.api_secret else None,
        body.label,
    )
    providers.invalidate(user.id)
    anyio.from_thread.run(streams.reset)  # drop any live stream that used the old credential
    # Only identifiers are audited - never the key or secret.
    audit.record(
        "credentials.save",
        user=user,
        entity_type="api_credential",
        entity_id=f"{provider}:{mode}",
        request=request,
        details={"provider": provider, "mode": mode, "key_hint": meta.key_hint},
    )
    return _out(meta)


@router.delete("/{provider}/{mode}", status_code=204)
def delete_credential(
    provider: ProviderPath,
    mode: ModePath,
    request: Request,
    user: CurrentUser,
    service: CredentialService = Depends(get_credentials),
    providers: ProviderManager = Depends(get_providers),
    streams: StreamService = Depends(get_stream_service),
    audit: AuditService = Depends(get_audit),
) -> Response:
    service.delete(user.id, provider, mode)
    providers.invalidate(user.id)
    anyio.from_thread.run(streams.reset)
    audit.record(
        "credentials.delete",
        user=user,
        entity_type="api_credential",
        entity_id=f"{provider}:{mode}",
        request=request,
    )
    return Response(status_code=204)


@router.post("/{provider}/{mode}/verify")
def verify_credential(
    provider: ProviderPath,
    mode: ModePath,
    request: Request,
    user: CurrentUser,
    service: CredentialService = Depends(get_credentials),
    providers: ProviderManager = Depends(get_providers),
    audit: AuditService = Depends(get_audit),
) -> dict[str, Any]:
    """Calls the provider with the stored credential and reports what it can actually do."""
    if provider == "telegram":
        raise UnsupportedCapability("Telegram verification arrives with the Telegram phase")
    info: ProviderAccountInfo | None = None
    try:
        info = providers.provider_for(user.id, provider, mode).verify_credentials()
        status = (
            "ok"
            if info.account_ok and info.data_ok
            else ("partial" if info.account_ok or info.data_ok else "failed")
        )
        message = "; ".join(info.messages) or None
    except ProviderError as exc:
        status, message = "error", f"{exc.code}: {exc.message}"
    service.record_verification(user.id, provider, mode, status, message)
    audit.record(
        "credentials.verify",
        user=user,
        entity_type="api_credential",
        entity_id=f"{provider}:{mode}",
        outcome="success" if status == "ok" else "failure",
        request=request,
        details={"status": status},
    )
    return {"status": status, "message": message, "info": info.model_dump(mode="json") if info else None}
