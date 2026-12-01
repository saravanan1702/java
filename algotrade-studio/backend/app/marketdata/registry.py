"""Provider registry: maps a provider key to its static capabilities and a factory."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings
from app.marketdata.base import MarketDataProvider, ProviderCapabilities
from app.marketdata.errors import InvalidProviderRequest

# factory(api_key, api_secret, mode, settings) -> provider
ProviderFactory = Callable[[str, str, str, Settings], MarketDataProvider]


@dataclass(frozen=True)
class ProviderRegistration:
    key: str
    capabilities: ProviderCapabilities
    factory: ProviderFactory
    #: credential modes accepted for this provider
    modes: tuple[str, ...] = ("paper", "live")
    #: whether a secret half is required in addition to the key
    requires_secret: bool = True


class ProviderRegistry:
    def __init__(self) -> None:
        self._items: dict[str, ProviderRegistration] = {}

    def register(self, registration: ProviderRegistration) -> None:
        if registration.key in self._items:
            raise ValueError(f"provider {registration.key!r} already registered")
        self._items[registration.key] = registration

    def get(self, key: str) -> ProviderRegistration:
        try:
            return self._items[key]
        except KeyError:
            raise InvalidProviderRequest(
                f"Unknown provider {key!r}. Available: {', '.join(sorted(self._items)) or 'none'}"
            ) from None

    def all(self) -> list[ProviderRegistration]:
        return list(self._items.values())

    def keys(self) -> list[str]:
        return list(self._items)


def build_default_registry() -> ProviderRegistry:
    from app.marketdata.alpaca.provider import ALPACA_CAPABILITIES, create_alpaca_provider

    registry = ProviderRegistry()
    registry.register(
        ProviderRegistration(
            key="alpaca",
            capabilities=ALPACA_CAPABILITIES,
            factory=create_alpaca_provider,
        )
    )
    return registry
