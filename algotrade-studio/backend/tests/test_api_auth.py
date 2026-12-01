from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.security import create_access_token
from app.db import models
from app.main import create_app
from tests.conftest import STRONG_PASSWORD, make_settings
from tests.fakes.provider import make_registry


def register(client: TestClient, username="trader", password=STRONG_PASSWORD):
    return client.post("/api/auth/register", json={"username": username, "password": password})


def login(client: TestClient, username="trader", password=STRONG_PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


# ----------------------------------------------------------------------------- setup flow
def test_first_run_flow(client):
    assert client.get("/api/auth/status").json() == {"setup_required": True, "registration_open": False}
    resp = register(client, "Trader")
    assert resp.status_code == 201
    body = resp.json()
    assert body["user"] == {"id": 1, "username": "trader", "is_admin": True, "last_login_at": None}
    assert body["token_type"] == "bearer" and body["expires_in"] == 3600
    assert client.get("/api/auth/status").json()["setup_required"] is False


def test_registration_closes_after_first_user(client, auth_headers):
    resp = register(client, "intruder")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "registration_closed"


def test_registration_can_be_opened_explicitly(tmp_path, world):
    app = create_app(make_settings(tmp_path, registration_open=True), registry=make_registry(world))
    from app.db.base import Base

    Base.metadata.create_all(app.state.db.engine)
    with TestClient(app) as c:
        assert register(c, "first").json()["user"]["is_admin"] is True
        second = register(c, "second")
        assert second.status_code == 201 and second.json()["user"]["is_admin"] is False
        assert register(c, "second").status_code == 409  # username taken


@pytest.mark.parametrize(
    ("username", "password", "code"),
    [("ab", STRONG_PASSWORD, "validation_error"), ("bad name!", STRONG_PASSWORD, "validation_error"),
     ("trader", "short", "weak_password"), ("trader", "alllowercaselongpassword", "weak_password")],
)  # fmt: skip
def test_registration_validation(client, username, password, code):
    resp = register(client, username, password)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == code


def test_validation_errors_never_echo_submitted_values(client):
    resp = client.post(
        "/api/auth/register", json={"username": "ok_user", "password": "SuperSecret1!", "x": "1"}
    )
    assert resp.status_code == 422
    assert "SuperSecret1!" not in resp.text


def test_passwords_are_stored_hashed(client, app):
    register(client)
    with app.state.db.session_scope() as s:
        stored = s.scalar(select(models.User)).password_hash
    assert stored.startswith("$argon2id$") and STRONG_PASSWORD not in stored


# ----------------------------------------------------------------------------- login
def test_login_success_updates_last_login(client, auth_headers):
    resp = login(client)
    assert resp.status_code == 200
    assert resp.json()["user"]["last_login_at"] is not None
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {resp.json()['access_token']}"})
    assert me.status_code == 200 and "password" not in me.text and me.json()["username"] == "trader"


def test_login_failures_are_indistinguishable(client, auth_headers):
    wrong_pw = login(client, password="Wrong-Password-1")
    no_user = login(client, username="ghost", password="Wrong-Password-1")
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()  # no user enumeration
    assert wrong_pw.headers["www-authenticate"] == "Bearer"


def test_account_locks_after_repeated_failures_even_for_correct_password(tmp_path, world):
    app = create_app(make_settings(tmp_path, login_max_failures=3), registry=make_registry(world))
    from app.db.base import Base

    Base.metadata.create_all(app.state.db.engine)
    with TestClient(app) as c:
        register(c)
        for _ in range(3):
            assert login(c, password="Wrong-Password-1").status_code == 401
        locked = login(c)  # correct password, but locked
        assert locked.status_code == 429 and locked.json()["error"]["code"] == "account_locked"
        assert int(locked.headers["retry-after"]) > 0
        with app.state.db.session_scope() as s:  # lock expires -> login works again
            user = s.scalar(select(models.User))
            user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
        assert login(c).status_code == 200


def test_successful_login_resets_failure_counter(client, auth_headers, app):
    for _ in range(2):
        login(client, password="Wrong-Password-1")
    assert login(client).status_code == 200
    with app.state.db.session_scope() as s:
        assert s.scalar(select(models.User)).failed_login_count == 0


def test_login_attempts_are_audited_without_passwords(client, auth_headers, app):
    login(client, password="Wrong-Password-1")
    login(client)
    with app.state.db.session_scope() as s:
        rows = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "auth.login")).all()
        outcomes = sorted(r.outcome for r in rows)
        dump = " ".join(str(r.details) for r in rows)
    assert outcomes == ["failure", "success"]
    assert "Wrong-Password-1" not in dump and STRONG_PASSWORD not in dump


# ----------------------------------------------------------------------------- authorization
@pytest.mark.parametrize(
    "path",
    ["/api/auth/me", "/api/system/status", "/api/system/audit-logs", "/api/system/logs", "/api/credentials",
     "/api/credentials/specs", "/api/market/providers", "/api/market/markets", "/api/market/session",
     "/api/market/bars?symbol=AAPL", "/api/market/quote/AAPL", "/api/market/instruments/AAPL",
     "/api/market/instruments/search?q=A", "/api/market/options/contracts?underlying=AAPL",
     "/api/market/stream/status"],
)  # fmt: skip
def test_every_protected_route_rejects_anonymous_requests(client, path):
    resp = client.get(path)
    assert resp.status_code == 401, path
    assert resp.json()["error"]["code"] == "unauthorized"


def test_mutating_routes_require_auth(client):
    assert client.put("/api/credentials/alpaca/paper", json={"api_key": "k" * 10}).status_code == 401
    assert client.delete("/api/credentials/alpaca/paper").status_code == 401
    assert client.post("/api/credentials/alpaca/paper/verify").status_code == 401
    assert client.post("/api/auth/logout").status_code == 401


def test_invalid_expired_and_orphaned_tokens_rejected(client, auth_headers, app, settings):
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.token"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401
    expired = create_access_token(settings, 1, now=datetime.now(UTC) - timedelta(hours=5))
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    ghost = create_access_token(settings, 999)
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {ghost}"})
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "invalid_token"
    with app.state.db.session_scope() as s:  # disabled accounts lose access immediately
        s.scalar(select(models.User)).is_active = False
    assert client.get("/api/auth/me", headers=auth_headers).status_code == 401


def test_admin_only_routes_forbidden_for_regular_users(tmp_path, world):
    app = create_app(make_settings(tmp_path, registration_open=True), registry=make_registry(world))
    from app.db.base import Base

    Base.metadata.create_all(app.state.db.engine)
    with TestClient(app) as c:
        register(c, "admin")
        token = register(c, "regular").json()["access_token"]
        h = {"Authorization": f"Bearer {token}"}
        assert c.get("/api/auth/me", headers=h).status_code == 200
        for path in ("/api/system/audit-logs", "/api/system/logs"):
            resp = c.get(path, headers=h)
            assert resp.status_code == 403 and resp.json()["error"]["code"] == "forbidden"


def test_logout_is_audited(client, auth_headers, app):
    assert client.post("/api/auth/logout", headers=auth_headers).status_code == 204
    with app.state.db.session_scope() as s:
        assert s.scalar(select(models.AuditLog).where(models.AuditLog.action == "auth.logout")) is not None


# ----------------------------------------------------------------------------- HTTP hardening
def test_security_headers(client):
    resp = client.get("/api/system/health")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert resp.headers["x-request-id"]


def test_unknown_host_header_is_rejected_dns_rebinding_guard(client):
    resp = client.get("/api/system/health", headers={"Host": "evil.example.com"})
    assert resp.status_code == 400


def test_cors_allows_only_configured_origins(client):
    ok = client.options("/api/auth/status", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})  # fmt: skip
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-credentials" not in ok.headers  # bearer tokens, no cookies
    bad = client.options("/api/auth/status", headers={
        "Origin": "http://evil.example", "Access-Control-Request-Method": "GET"})  # fmt: skip
    assert "access-control-allow-origin" not in bad.headers
    simple = client.get("/api/auth/status", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in simple.headers


def test_login_is_rate_limited(tmp_path, world):
    app = create_app(make_settings(tmp_path, rate_limit_auth_per_minute=3), registry=make_registry(world))
    from app.db.base import Base

    Base.metadata.create_all(app.state.db.engine)
    with TestClient(app) as c:
        statuses = [login(c, password="Wrong-Password-1").status_code for _ in range(5)]
        assert statuses[:3] == [401, 401, 401] and statuses[3:] == [429, 429]
        limited = login(c)
        assert limited.json()["error"]["code"] == "rate_limited" and int(limited.headers["retry-after"]) >= 1
        assert c.get("/api/system/health").status_code == 200  # other routes use their own bucket


def test_global_api_rate_limit(tmp_path, world):
    app = create_app(make_settings(tmp_path, rate_limit_default_per_minute=5), registry=make_registry(world))
    with TestClient(app) as c:
        codes = [c.get("/api/system/health").status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2


def test_unhandled_exceptions_return_generic_500_without_internals(tmp_path, world):
    app = create_app(make_settings(tmp_path), registry=make_registry(world))
    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise RuntimeError("secret-internal-detail /home/user/path")

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/boom")
    assert resp.status_code == 500 and resp.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    assert "secret-internal-detail" not in resp.text


def test_docs_disabled_in_production(tmp_path, world):
    app = create_app(make_settings(tmp_path, environment="production"), registry=make_registry(world))
    with TestClient(app) as c:
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_audit_log_endpoint_pagination_and_filter(client, auth_headers):
    login(client, password="Wrong-Password-1")
    page = client.get("/api/system/audit-logs?limit=1", headers=auth_headers).json()
    assert page["total"] >= 2 and len(page["items"]) == 1
    only = client.get("/api/system/audit-logs?action=auth.login", headers=auth_headers).json()
    assert only["total"] == 1 and only["items"][0]["outcome"] == "failure"
