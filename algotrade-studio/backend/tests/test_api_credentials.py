from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from app.core.logging import ring_buffer
from app.marketdata.types import ProviderAccountInfo

KEY = "PKABCDEFGHIJKLMNOP12"
SECRET = "s3cr3t-VALUE-never-leak-0123456789abcdef"


def put(client, headers, mode="paper", key=KEY, secret=SECRET, **extra):
    return client.put(
        f"/api/credentials/alpaca/{mode}",
        headers=headers,
        json={"api_key": key, "api_secret": secret, **extra},
    )


def raw_rows(app):
    with app.state.db.engine.connect() as conn:
        return conn.execute(text("SELECT * FROM api_credentials")).mappings().all()


def test_specs_describe_what_can_be_stored(client, auth_headers):
    specs = {s["provider"]: s for s in client.get("/api/credentials/specs", headers=auth_headers).json()}
    assert specs["alpaca"]["modes"] == ["paper", "live"] and specs["alpaca"]["requires_secret"] is True
    assert specs["telegram"]["modes"] == ["none"] and specs["telegram"]["requires_secret"] is False


def test_saved_secrets_are_encrypted_at_rest(client, auth_headers, app):
    assert put(client, auth_headers).status_code == 200
    (row,) = raw_rows(app)
    blob = " ".join(str(v) for v in row.values())
    assert KEY not in blob and SECRET not in blob  # plaintext appears nowhere in the table
    assert row["api_key_encrypted"].startswith("gAAAA")  # Fernet token
    assert row["key_hint"] == "****OP12"
    # ...and it decrypts back with the app's cipher
    cipher = app.state.credentials._cipher
    assert cipher.decrypt(row["api_key_encrypted"]) == KEY
    assert cipher.decrypt(row["api_secret_encrypted"]) == SECRET


def test_api_never_returns_secrets(client, auth_headers):
    saved = put(client, auth_headers, label="my paper key").json()
    listed = client.get("/api/credentials", headers=auth_headers).json()
    for payload in (saved, listed):
        text_ = str(payload)
        assert KEY not in text_ and SECRET not in text_
    assert (
        saved["key_hint"] == "****OP12" and saved["has_secret"] is True and saved["label"] == "my paper key"
    )
    assert set(saved) == {
        "provider", "mode", "label", "key_hint", "has_secret", "last_verified_at",
        "last_verify_status", "last_verify_message", "updated_at", "warnings",
    }  # fmt: skip


def test_secrets_never_reach_logs_or_audit_trail(client, auth_headers, caplog):
    caplog.set_level(logging.DEBUG)
    put(client, auth_headers)
    client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers)
    audit = client.get("/api/system/audit-logs", headers=auth_headers).text
    logs = client.get("/api/system/logs?level=DEBUG&limit=1000", headers=auth_headers).text
    everything = audit + logs + caplog.text + " ".join(r["message"] for r in ring_buffer.snapshot(limit=1000))
    assert KEY not in everything and SECRET not in everything
    assert "credentials.save" in audit and "****OP12" in audit  # the event IS recorded, just not the secret


def test_paper_and_live_are_stored_separately(client, auth_headers, app):
    put(client, auth_headers, "paper")
    put(client, auth_headers, "live", key="AKLIVEKEY0123456789", secret="live-secret-0123456789")
    modes = sorted(c["mode"] for c in client.get("/api/credentials", headers=auth_headers).json())
    assert modes == ["live", "paper"]
    assert client.delete("/api/credentials/alpaca/paper", headers=auth_headers).status_code == 204
    left = client.get("/api/credentials", headers=auth_headers).json()
    assert [c["mode"] for c in left] == ["live"]  # deleting paper does not touch live


def test_warns_when_key_prefix_contradicts_selected_mode(client, auth_headers):
    live_as_paper = put(client, auth_headers, "paper", key="AKLIVEKEY0123456789").json()
    assert any("LIVE" in w for w in live_as_paper["warnings"])
    paper_as_live = put(client, auth_headers, "live", key="PKPAPERKEY012345678").json()
    assert any("PAPER" in w for w in paper_as_live["warnings"])
    assert put(client, auth_headers, "paper", key=KEY).json()["warnings"] == []


def test_resaving_replaces_the_secret_and_resets_verification(client, auth_headers, app):
    put(client, auth_headers)
    client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers)
    assert client.get("/api/credentials", headers=auth_headers).json()[0]["last_verify_status"] == "ok"
    new = put(client, auth_headers, key="PKNEWKEYNEWKEYNEW123", secret="another-secret-0123456789").json()
    assert new["last_verify_status"] is None and new["key_hint"] == "****W123"
    assert len(raw_rows(app)) == 1  # updated in place


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/credentials/alpaca/paper", {"api_key": "short", "api_secret": SECRET}),  # too short
        ("/api/credentials/alpaca/paper", {"api_key": "has space in key1", "api_secret": SECRET}),
        ("/api/credentials/alpaca/paper", {"api_key": KEY}),  # missing required secret
        ("/api/credentials/alpaca/paper", {"api_key": KEY, "api_secret": SECRET, "extra": 1}),
        ("/api/credentials/alpaca/sandbox", {"api_key": KEY, "api_secret": SECRET}),  # bad mode
        ("/api/credentials/nosuch/paper", {"api_key": KEY, "api_secret": SECRET}),  # bad provider
        ("/api/credentials/telegram/none", {"api_key": "123456:ABCDEF-token-123", "api_secret": SECRET}),
    ],
)  # fmt: skip
def test_invalid_credential_payloads_rejected(client, auth_headers, path, body):
    resp = client.put(path, headers=auth_headers, json=body)
    assert resp.status_code in (400, 422), resp.text
    assert SECRET not in resp.text


def test_telegram_token_is_stored_without_a_secret_half(client, auth_headers):
    resp = client.put(
        "/api/credentials/telegram/none",
        headers=auth_headers,
        json={"api_key": "123456789:AAH-telegram-bot-token-value"},
    )
    assert resp.status_code == 200 and resp.json()["has_secret"] is False


def test_deleting_missing_credential_is_404(client, auth_headers):
    resp = client.delete("/api/credentials/alpaca/live", headers=auth_headers)
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_found"


# ----------------------------------------------------------------------------- verification
def test_verify_ok_is_recorded(client, auth_headers, world):
    put(client, auth_headers)
    resp = client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers).json()
    assert resp["status"] == "ok" and resp["info"]["account_ok"] and resp["info"]["data_ok"]
    assert "buying_power" not in str(resp)
    meta = client.get("/api/credentials", headers=auth_headers).json()[0]
    assert meta["last_verify_status"] == "ok" and meta["last_verified_at"]
    assert world.built_with[-1] == (KEY, SECRET, "paper")  # decrypted secrets reached the provider only


def test_verify_reports_partial_and_failed_states(client, auth_headers, world):
    put(client, auth_headers)
    world.verify_result = ProviderAccountInfo(
        provider="alpaca",
        mode="paper",
        account_ok=True,
        data_ok=False,
        messages=["Market data: not permitted"],
    )
    partial = client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers).json()
    assert partial["status"] == "partial" and "not permitted" in partial["message"]
    world.verify_result = ProviderAccountInfo(
        provider="alpaca", mode="paper", account_ok=False, data_ok=False, messages=["Trading API: rejected"]
    )
    assert (
        client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers).json()["status"] == "failed"
    )


def test_verify_without_credentials_is_a_clear_error(client, auth_headers):
    resp = client.post("/api/credentials/alpaca/paper/verify", headers=auth_headers).json()
    assert resp["status"] == "error" and "provider_not_configured" in resp["message"]


def test_verify_uses_the_requested_mode_only(client, auth_headers, world):
    put(client, auth_headers, "paper")
    resp = client.post("/api/credentials/alpaca/live/verify", headers=auth_headers).json()
    assert resp["status"] == "error"  # live not configured, paper must not be substituted
    assert all(mode != "live" for *_, mode in world.built_with)


def test_telegram_verification_not_available_yet(client, auth_headers):
    assert client.post("/api/credentials/telegram/none/verify", headers=auth_headers).status_code == 501


def test_changing_credentials_rebuilds_the_provider(client, auth_headers, world):
    put(client, auth_headers)
    client.get("/api/market/quote/AAPL", headers=auth_headers)
    client.get("/api/market/session", headers=auth_headers)
    assert len(world.built_with) == 1  # provider instance is cached between requests
    put(client, auth_headers, key="PKROTATEDKEY0123456789", secret="rotated-secret-0123456789")
    client.get("/api/market/quote/MSFT", headers=auth_headers)
    assert len(world.built_with) == 2 and world.built_with[-1][0] == "PKROTATEDKEY0123456789"


def test_decrypt_failure_is_reported_not_crashed(client, auth_headers, app):
    put(client, auth_headers)
    with app.state.db.engine.begin() as conn:
        conn.execute(text("UPDATE api_credentials SET api_key_encrypted = 'corrupted'"))
    resp = client.get("/api/market/quote/AAPL", headers=auth_headers)
    assert resp.status_code == 500 and resp.json()["error"]["code"] == "credential_decrypt_failed"
