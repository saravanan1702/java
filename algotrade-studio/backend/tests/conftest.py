"""Shared fixtures.

Tests never touch the network. Provider behaviour is exercised with injected fake SDK
clients and (for streaming) a local WebSocket server that speaks Alpaca's protocol.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

# Required secrets for Settings(); set before any app module reads the environment.
os.environ.setdefault("ALGO_JWT_SECRET", "test-" + "j" * 48)
os.environ.setdefault("ALGO_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ["ALGO_ENVIRONMENT"] = "test"

from app.core.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.fakes.provider import FakeWorld, make_registry  # noqa: E402

STRONG_PASSWORD = "Correct-Horse-9-Battery"


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        "auto_migrate": False,
        "jwt_secret": "test-" + "j" * 48,
        "encryption_key": Fernet.generate_key().decode(),
        "allowed_hosts": ["testserver", "localhost", "127.0.0.1"],
        "cors_origins": ["http://localhost:5173"],
        "rate_limit_default_per_minute": 10_000,
        "rate_limit_auth_per_minute": 10_000,
        "status_push_interval_seconds": 0.2,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def world() -> FakeWorld:
    return FakeWorld()


@pytest.fixture
def app(settings: Settings, world: FakeWorld):
    """App wired to a fake provider (real interface, no vendor SDK, no network)."""
    application = create_app(settings, registry=make_registry(world))
    Base.metadata.create_all(application.state.db.engine)
    return application


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://testserver") as c:
        yield c


@pytest.fixture
def auth_headers(client: TestClient) -> dict[str, str]:
    """Creates the first (admin) user and returns its bearer header."""
    resp = client.post("/api/auth/register", json={"username": "trader", "password": STRONG_PASSWORD})
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """URL of a reachable PostgreSQL test database, or skip. Override with TEST_POSTGRES_URL."""
    from sqlalchemy import create_engine, text

    url = os.environ.get(
        "TEST_POSTGRES_URL",
        "postgresql+psycopg://algotrade_test:algotrade_test@127.0.0.1:5432/algotrade_test",
    )
    try:
        engine = create_engine(url, connect_args={"connect_timeout": 2})
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        # Start every Postgres test from an empty schema.
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable ({type(exc).__name__}); set TEST_POSTGRES_URL")
    return url
