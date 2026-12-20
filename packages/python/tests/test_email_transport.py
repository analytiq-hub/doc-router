"""Phase 1a (docs/aws_marketplace_ami_plan.md): email is optional. Transport selection (SES / SMTP /
none), SMTP sending, behavior without email (no self-registration, link-only invitations, no
verification emails), the sysadmin email settings API, and the public capabilities endpoint."""

import os
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

import analytiq_data as ad
from app import email_transport, email_utils
from app.main import app
from app.session_jwt import mint_session_jwt

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

assert os.environ["ENV"] == "pytest"


@pytest.fixture(autouse=True)
def _no_email_env(monkeypatch):
    """Start every test with no transport configured by the environment."""
    for name in ("EMAIL_TRANSPORT", "SES_FROM_EMAIL", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_SECURITY"):
        monkeypatch.delenv(name, raising=False)


def _client():
    return ad.common.get_analytiq_client()


async def _sysadmin(db) -> dict:
    uid = str((await db.users.insert_one({
        "email": "sys-1a@example.com", "name": "Sys", "email_verified": True,
        "system_role": "sysadmin", "created_at": datetime.now(UTC),
    })).inserted_id)
    return {"Authorization": f"Bearer {mint_session_jwt(user_id=uid, user_name='Sys', email='sys-1a@example.com')}"}


async def _save_smtp(db, **over):
    fields = {"host": "smtp.example.com", "port": 587, "username": "mailer", "from_email": "noreply@example.com", "security": "starttls"}
    fields.update(over)
    await ad.cloud.save_smtp_config(db, fields, password=over.get("password", "s3cret"))


# --- transport selection ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_none_when_nothing_configured(test_db):
    assert await email_transport.get_email_transport(_client()) == "none"
    assert await email_transport.email_enabled(_client()) is False


@pytest.mark.asyncio
async def test_ses_when_ses_from_email_set(test_db, monkeypatch):
    monkeypatch.setenv("SES_FROM_EMAIL", "noreply@example.com")
    assert await email_transport.get_email_transport(_client()) == "ses"


@pytest.mark.asyncio
async def test_smtp_settings_win_over_ses(test_db, monkeypatch):
    monkeypatch.setenv("SES_FROM_EMAIL", "noreply@example.com")
    await _save_smtp(test_db)
    assert await email_transport.get_email_transport(_client()) == "smtp"


@pytest.mark.asyncio
@pytest.mark.parametrize("forced", ["none", "ses", "smtp"])
async def test_email_transport_env_is_a_hard_override(test_db, monkeypatch, forced):
    monkeypatch.setenv("SES_FROM_EMAIL", "noreply@example.com")
    await _save_smtp(test_db)
    monkeypatch.setenv("EMAIL_TRANSPORT", forced)
    assert await email_transport.get_email_transport(_client()) == forced


@pytest.mark.asyncio
async def test_invalid_email_transport_value_is_ignored(test_db, monkeypatch):
    monkeypatch.setenv("EMAIL_TRANSPORT", "carrier-pigeon")
    assert email_transport.forced_transport() is None
    assert await email_transport.get_email_transport(_client()) == "none"


# --- SMTP settings: env seeds, the database wins ------------------------------------------------


@pytest.mark.asyncio
async def test_smtp_env_seeds_the_database_once(test_db, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "relay.corp.local")
    monkeypatch.setenv("SMTP_PORT", "2525")
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "env-pass")
    monkeypatch.setenv("SMTP_FROM", "docs@corp.local")
    cfg = await ad.cloud.get_smtp_config(_client())
    assert cfg == {"host": "relay.corp.local", "port": 2525, "username": "u", "password": "env-pass", "from_email": "docs@corp.local", "security": "starttls"}
    doc = await test_db.cloud_config.find_one({"type": "smtp"})
    assert doc["password"] != "env-pass"  # stored encrypted
    assert ad.crypto.decrypt_secret(doc["password"]) == "env-pass"


@pytest.mark.asyncio
async def test_saved_settings_win_over_changed_env(test_db, monkeypatch):
    await _save_smtp(test_db, host="saved.example.com")
    monkeypatch.setenv("SMTP_HOST", "env.example.com")
    assert (await ad.cloud.get_smtp_config(_client()))["host"] == "saved.example.com"


@pytest.mark.asyncio
async def test_save_keeps_or_clears_password(test_db):
    await _save_smtp(test_db, password="first")
    await ad.cloud.save_smtp_config(test_db, {"host": "h2", "port": 465, "security": "ssl"}, password=None)
    cfg = await ad.cloud.get_smtp_config(_client())
    assert cfg["host"] == "h2" and cfg["password"] == "first"
    await ad.cloud.save_smtp_config(test_db, {"host": "h2"}, password="")
    assert (await ad.cloud.get_smtp_config(_client()))["password"] == ""


# --- sending ------------------------------------------------------------------------------------


def _smtp_mocks():
    server = MagicMock()
    server.__enter__ = MagicMock(return_value=server)
    server.__exit__ = MagicMock(return_value=False)
    return server


@pytest.mark.asyncio
async def test_send_via_smtp_starttls_login_and_message(test_db):
    await _save_smtp(test_db)
    server = _smtp_mocks()
    with patch("app.email_transport.smtplib.SMTP", return_value=server) as smtp_cls, patch(
        "app.email_transport.smtplib.SMTP_SSL"
    ) as ssl_cls:
        await email_utils.send_email(_client(), to_email="to@example.com", subject="Hi", content="<p>Hello</p>")
    smtp_cls.assert_called_once()
    assert smtp_cls.call_args.args[:2] == ("smtp.example.com", 587)
    ssl_cls.assert_not_called()
    server.starttls.assert_called_once()
    server.login.assert_called_once_with("mailer", "s3cret")
    msg = server.send_message.call_args.args[0]
    assert msg["To"] == "to@example.com" and msg["From"] == "noreply@example.com" and msg["Subject"] == "Hi"
    assert "<p>Hello</p>" in msg.get_body(preferencelist=("html",)).get_content()


@pytest.mark.asyncio
async def test_send_via_smtp_ssl_without_login(test_db):
    await _save_smtp(test_db, port=465, security="ssl", username="", password="")
    server = _smtp_mocks()
    with patch("app.email_transport.smtplib.SMTP_SSL", return_value=server) as ssl_cls:
        await email_utils.send_email(_client(), to_email="to@example.com", subject="Hi", content="x")
    assert ssl_cls.call_args.args[:2] == ("smtp.example.com", 465)
    server.starttls.assert_not_called()
    server.login.assert_not_called()
    server.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_smtp_failure_raises(test_db):
    await _save_smtp(test_db)
    server = _smtp_mocks()
    server.send_message.side_effect = OSError("connection refused")
    with patch("app.email_transport.smtplib.SMTP", return_value=server):
        with pytest.raises(Exception, match="connection refused"):
            await email_utils.send_email(_client(), to_email="to@example.com", subject="Hi", content="x")


@pytest.mark.asyncio
async def test_send_with_no_transport_raises_not_configured(test_db):
    with pytest.raises(email_transport.EmailNotConfiguredError):
        await email_utils.send_email(_client(), to_email="to@example.com", subject="Hi", content="x")


@pytest.mark.asyncio
async def test_ses_path_unchanged(test_db, monkeypatch):
    monkeypatch.setenv("SES_FROM_EMAIL", "noreply@example.com")
    with patch("app.email_utils._send_ses", new_callable=AsyncMock, return_value=True) as ses:
        await email_utils.send_email(_client(), to_email="to@example.com", subject="Hi", content="x")
    assert ses.call_args.args[1:] == ("to@example.com", "noreply@example.com", "Hi", "x")


# --- without email: registration, invitations, verification -------------------------------------


def test_register_forbidden_without_email(test_db):
    r = TestClient(app).post("/v0/account/auth/register", json={"email": "new@example.com", "password": "long-enough-1", "name": "N"})
    assert r.status_code == 403
    assert "email is not configured" in r.json()["detail"]


@pytest.mark.asyncio
async def test_register_allowed_with_smtp(test_db):
    await _save_smtp(test_db)
    with patch("app.routes.account_auth.send_registration_verification_email_for_user", new_callable=AsyncMock):
        r = TestClient(app).post("/v0/account/auth/register", json={"email": "new2@example.com", "password": "long-enough-1", "name": "N"})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_capabilities(test_db, monkeypatch):
    c = TestClient(app)
    monkeypatch.delenv("AUTH_GOOGLE_ID", raising=False)
    monkeypatch.delenv("AUTH_GITHUB_ID", raising=False)
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    assert c.get("/v0/account/auth/capabilities").json() == {
        "email_enabled": False, "registration_enabled": False, "google": False, "github": False,
        "deployment_mode": "default", "initial_admin_sign_in": False,
    }
    await _save_smtp(test_db)
    monkeypatch.setenv("AUTH_GOOGLE_ID", "gid")
    monkeypatch.setenv("AUTH_GOOGLE_SECRET", "gsecret")
    caps = c.get("/v0/account/auth/capabilities").json()
    assert caps["email_enabled"] and caps["registration_enabled"] and caps["google"] and not caps["github"]


@pytest.mark.asyncio
async def test_invitation_without_email_is_kept_and_returns_link(test_db):
    headers = await _sysadmin(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock) as send:
        r = TestClient(app).post("/v0/account/email/invitations", json={"email": "invitee@example.com"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email_sent"] is False
    assert "/auth/accept-invitation?token=inv_" in body["invitation_url"]
    send.assert_not_called()
    assert await test_db.invitations.find_one({"_id": ObjectId(body["id"])}) is not None


@pytest.mark.asyncio
async def test_invitation_with_email_sends_and_returns_link(test_db):
    await _save_smtp(test_db)
    headers = await _sysadmin(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock) as send:
        r = TestClient(app).post("/v0/account/email/invitations", json={"email": "invitee2@example.com"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["email_sent"] is True and r.json()["invitation_url"]
    send.assert_called_once()


@pytest.mark.asyncio
async def test_invitation_send_failure_deletes_it(test_db):
    await _save_smtp(test_db)
    headers = await _sysadmin(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock, side_effect=Exception("smtp down")):
        r = TestClient(app).post("/v0/account/email/invitations", json={"email": "invitee3@example.com"}, headers=headers)
    assert r.status_code == 500
    assert await test_db.invitations.count_documents({"email": "invitee3@example.com"}) == 0


@pytest.mark.asyncio
async def test_admin_verification_resend_needs_email(test_db):
    headers = await _sysadmin(test_db)
    uid = str((await test_db.users.insert_one({"email": "unver@example.com", "name": "U", "email_verified": False, "created_at": datetime.now(UTC)})).inserted_id)
    r = TestClient(app).post(f"/v0/account/email/verification/send/{uid}", headers=headers)
    assert r.status_code == 400 and "not configured" in r.json()["detail"]


# --- sysadmin email settings API -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_settings_api_roundtrip_never_returns_password(test_db):
    headers = await _sysadmin(test_db)
    c = TestClient(app)
    assert c.get("/v0/account/email/settings", headers=headers).json()["transport"] == "none"

    r = c.put("/v0/account/email/smtp", headers=headers, json={
        "host": "smtp.example.com", "port": 587, "username": "mailer", "password": "pw-1",
        "from_email": "noreply@example.com", "security": "starttls",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["transport"] == "smtp" and body["smtp"]["has_password"] is True
    assert "pw-1" not in r.text and "password\":" not in r.text.replace("has_password", "")

    r = c.put("/v0/account/email/smtp", headers=headers, json={"host": "smtp2.example.com", "from_email": "a@example.com"})
    assert r.json()["smtp"]["host"] == "smtp2.example.com" and r.json()["smtp"]["has_password"] is True  # kept

    r = c.delete("/v0/account/email/smtp", headers=headers)
    assert r.json()["transport"] == "none" and r.json()["smtp"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,detail",
    [
        ({"host": " "}, "host is required"),
        ({"host": "h", "port": 0, "from_email": "a@b.c"}, "port"),
        ({"host": "h", "security": "tls13", "from_email": "a@b.c"}, "security"),
        ({"host": "h"}, "from"),
    ],
)
async def test_settings_api_validation(test_db, payload, detail):
    headers = await _sysadmin(test_db)
    r = TestClient(app).put("/v0/account/email/smtp", headers=headers, json=payload)
    assert r.status_code == 400 and detail in r.json()["detail"]


@pytest.mark.asyncio
async def test_settings_api_is_sysadmin_only(test_db):
    uid = str((await test_db.users.insert_one({"email": "plain-1a@example.com", "name": "P", "email_verified": True, "created_at": datetime.now(UTC)})).inserted_id)
    headers = {"Authorization": f"Bearer {mint_session_jwt(user_id=uid, user_name='P', email='plain-1a@example.com')}"}
    c = TestClient(app)
    assert c.get("/v0/account/email/settings", headers=headers).status_code == 403
    assert c.put("/v0/account/email/smtp", headers=headers, json={"host": "h", "from_email": "a@b.c"}).status_code == 403
    assert c.post("/v0/account/email/test", headers=headers, json={"to_email": "x@example.com"}).status_code == 403


@pytest.mark.asyncio
async def test_test_email_endpoint(test_db):
    headers = await _sysadmin(test_db)
    c = TestClient(app)
    assert c.post("/v0/account/email/test", headers=headers, json={"to_email": "me@example.com"}).status_code == 400

    await _save_smtp(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock) as send:
        r = c.post("/v0/account/email/test", headers=headers, json={"to_email": "me@example.com"})
    assert r.status_code == 200 and r.json()["transport"] == "smtp"
    assert send.call_args.kwargs["to_email"] == "me@example.com"

    with patch("app.email_utils.send_email", new_callable=AsyncMock, side_effect=Exception("auth failed")):
        r = c.post("/v0/account/email/test", headers=headers, json={"to_email": "me@example.com"})
    assert r.status_code == 502 and "auth failed" in r.json()["detail"]
