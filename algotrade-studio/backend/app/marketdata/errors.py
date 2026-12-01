"""Provider error hierarchy. Subclasses `AppError`, so each maps straight to an HTTP
response with a stable machine-readable ``code``."""

from __future__ import annotations

from typing import Any

from app.core.errors import AppError


class ProviderError(AppError):
    status_code = 502
    code = "provider_error"
    #: Whether retrying the same call later may succeed.
    retryable = False

    def __init__(self, message: str, **kw: Any) -> None:
        self.retry_after: float | None = kw.pop("retry_after", None)
        super().__init__(message, **kw)


class ProviderNotConfigured(ProviderError):
    status_code = 503
    code = "provider_not_configured"


class ProviderAuthError(ProviderError):
    """Credentials rejected by the provider."""

    status_code = 502
    code = "provider_auth_failed"


class ProviderPermissionError(ProviderError):
    """Credentials are valid but the subscription/plan does not allow this data."""

    status_code = 502
    code = "provider_permission_denied"


class ProviderRateLimited(ProviderError):
    status_code = 429
    code = "provider_rate_limited"
    retryable = True


class ProviderUnavailable(ProviderError):
    status_code = 503
    code = "provider_unavailable"
    retryable = True


class UnsupportedCapability(ProviderError):
    status_code = 501
    code = "unsupported_capability"


class InvalidProviderRequest(ProviderError):
    status_code = 400
    code = "invalid_request"


class SymbolNotFound(ProviderError):
    status_code = 404
    code = "symbol_not_found"


class DataValidationError(ProviderError):
    status_code = 502
    code = "data_validation_failed"
