"""Builds (and caches) market-data provider instances from stored credentials."""

from __future__ import annotations

import threading
from datetime import datetime

from app.core.config import Settings
from app.marketdata.base import MarketDataProvider
from app.marketdata.registry import ProviderRegistry
from app.services.credentials import CredentialService

DEFAULT_PROVIDER = "alpaca"


class ProviderManager:
    """One provider instance per (user, provider, mode), rebuilt when the stored
    credential changes. Keeping the instance alive preserves its rate limiter state and
    asset-list cache between requests."""

    def __init__(
        self, credentials: CredentialService, registry: ProviderRegistry, settings: Settings
    ) -> None:
        self._credentials = credentials
        self._registry = registry
        self._settings = settings
        self._cache: dict[tuple[int, str, str], tuple[datetime, MarketDataProvider]] = {}
        self._lock = threading.Lock()

    @property
    def registry(self) -> ProviderRegistry:
        return self._registry

    @property
    def settings(self) -> Settings:
        return self._settings

    def provider_for(
        self, user_id: int, provider_key: str = DEFAULT_PROVIDER, mode: str | None = None
    ) -> MarketDataProvider:
        """Raises `ProviderNotConfigured` if no credentials are stored for the mode."""
        registration = self._registry.get(provider_key)
        mode = mode or self._settings.market_data_credential_mode
        api_key, api_secret, updated_at = self._credentials.get_secrets(user_id, provider_key, mode)
        cache_key = (user_id, provider_key, mode)
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached and cached[0] == updated_at:
                return cached[1]
            provider = registration.factory(api_key, api_secret or "", mode, self._settings)
            self._cache[cache_key] = (updated_at, provider)
            return provider

    def invalidate(self, user_id: int | None = None) -> None:
        with self._lock:
            if user_id is None:
                self._cache.clear()
            else:
                for key in [k for k in self._cache if k[0] == user_id]:
                    del self._cache[key]

    def is_configured(self, user_id: int, provider_key: str = DEFAULT_PROVIDER) -> bool:
        mode = self._settings.market_data_credential_mode
        return self._credentials.get_meta(user_id, provider_key, mode) is not None
