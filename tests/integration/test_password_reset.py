"""
tests/integration/test_password_reset.py

End-to-end PostgreSQL-backed integration tests for DevTrace password recovery:
- POST /auth/forgot-password
- POST /auth/reset-password
- Email delivery service & error handling
- Rate limiting, enumeration prevention, single-use tokens, and Scrypt login
"""

from datetime import datetime, timedelta, timezone
import logging
import smtplib
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.main import app
from app.models.entities import PasswordResetToken, User
from app.services.email_service import (
    EmailDeliveryError,
    build_password_reset_url,
    render_password_reset_email,
    send_password_reset_email,
)
from app.services.password_reset_service import (
    hash_reset_token,
    password_reset_rate_limiter,
)


GENERIC_MESSAGE = (
    "If an account exists for this email, password reset instructions will be sent."
)


@pytest.fixture()
def isolated_db(test_engine):
    """
    Provide a PostgreSQL session wrapped in an outer rolled-back transaction
    with savepoint support so service-level commit()/rollback() work naturally.
    """
    connection = test_engine.connect()
    outer_tx = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    try:
        yield session
    finally:
        session.close()
        if outer_tx.is_active:
            outer_tx.rollback()
        connection.close()


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    password_reset_rate_limiter.reset()
    yield
    password_reset_rate_limiter.reset()


@pytest.fixture()
def api_client(isolated_db: Session):
    def _override_get_db():
        yield isolated_db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def smtp_configured():
    with (
        patch.object(settings, "smtp_host", "smtp.example.test"),
        patch.object(settings, "smtp_port", 587),
        patch.object(settings, "smtp_username", "mailer"),
        patch.object(settings, "smtp_password", SecretStr("super-secret-smtp-pass")),
        patch.object(settings, "smtp_from_email", "no-reply@devtrace.test"),
        patch.object(settings, "smtp_use_tls", True),
        patch.object(settings, "smtp_use_ssl", False),
        patch.object(settings, "frontend_url", "http://localhost:5173"),
    ):
        yield


def _create_user(db: Session, password: str = "OldPassword123!") -> User:
    suffix = uuid4().hex[:10]
    user = User(
        name=f"Reset Tester {suffix}",
        email=f"reset_{suffix}@example.com",
        role="developer",
        password_hash=hash_password(password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_forgot_password_existing_user_stores_hashed_token_and_sends_email(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
    caplog,
):
    user = _create_user(isolated_db)
    sent_payloads: list[dict] = []

    def _capture_email(**kwargs):
        sent_payloads.append(kwargs)

    with (
        caplog.at_level(logging.DEBUG),
        patch(
            "app.services.password_reset_service.send_password_reset_email",
            side_effect=_capture_email,
        ),
    ):
        res = api_client.post("/auth/forgot-password", json={"email": user.email.upper()})

    assert res.status_code == 200
    assert res.json() == {"message": GENERIC_MESSAGE}
    assert len(sent_payloads) == 1

    raw_token = sent_payloads[0]["raw_token"]
    assert raw_token not in res.text
    assert raw_token not in caplog.text
    assert len(raw_token) >= 32

    records = list(
        isolated_db.scalars(
            select(PasswordResetToken).where(PasswordResetToken.user_id == user.user_id)
        ).all()
    )
    assert len(records) == 1
    assert records[0].token_hash != raw_token
    assert records[0].token_hash == hash_reset_token(raw_token)
    assert records[0].used_at is None
    assert records[0].expires_at.tzinfo is not None
    assert records[0].expires_at > datetime.now(timezone.utc)


def test_forgot_password_unknown_email_returns_same_generic_response(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
):
    mock_send = MagicMock()
    with patch(
        "app.services.password_reset_service.send_password_reset_email",
        mock_send,
    ):
        res = api_client.post(
            "/auth/forgot-password",
            json={"email": f"missing_{uuid4().hex[:8]}@example.com"},
        )

    assert res.status_code == 200
    assert res.json() == {"message": GENERIC_MESSAGE}
    mock_send.assert_not_called()


def test_forgot_password_unconfigured_smtp_fails_consistently_without_enumeration(
    api_client: TestClient,
    isolated_db: Session,
):
    user = _create_user(isolated_db)
    with (
        patch.object(settings, "smtp_host", ""),
        patch.object(settings, "smtp_from_email", ""),
    ):
        res_existing = api_client.post("/auth/forgot-password", json={"email": user.email})
        res_unknown = api_client.post(
            "/auth/forgot-password",
            json={"email": f"unknown_{uuid4().hex[:8]}@example.com"},
        )

    assert res_existing.status_code == 503
    assert res_unknown.status_code == 503
    assert res_existing.json() == res_unknown.json()

    count = isolated_db.scalars(
        select(PasswordResetToken).where(PasswordResetToken.user_id == user.user_id)
    ).all()
    assert len(count) == 0


def test_forgot_password_email_delivery_failure_rolls_back_token_and_hides_secrets(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
    caplog,
):
    user = _create_user(isolated_db)

    with (
        caplog.at_level(logging.INFO),
        patch(
            "app.services.email_service.smtplib.SMTP",
            side_effect=smtplib.SMTPConnectError(421, b"Service not available"),
        ),
    ):
        res = api_client.post("/auth/forgot-password", json={"email": user.email})

    assert res.status_code == 503
    assert "super-secret-smtp-pass" not in res.text
    assert "super-secret-smtp-pass" not in caplog.text
    assert "reset-password?token=" not in caplog.text

    # Failed delivery must roll back token creation
    records = isolated_db.scalars(
        select(PasswordResetToken).where(PasswordResetToken.user_id == user.user_id)
    ).all()
    assert len(records) == 0


def test_forgot_password_rate_limiting_applies_equally_to_known_and_unknown_emails(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
):
    unknown_email = f"rate_{uuid4().hex[:8]}@example.com"
    with (
        patch.object(settings, "password_reset_rate_limit_email_max", 2),
        patch.object(settings, "password_reset_rate_limit_ip_max", 10),
        patch("app.services.password_reset_service.send_password_reset_email"),
    ):
        r1 = api_client.post("/auth/forgot-password", json={"email": unknown_email})
        r2 = api_client.post("/auth/forgot-password", json={"email": unknown_email})
        r3 = api_client.post("/auth/forgot-password", json={"email": unknown_email})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers


def test_reset_password_full_flow_updates_scrypt_hash_and_blocks_old_password_and_reuse(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
):
    old_password = "OldPassword123!"
    new_password = "NewSecurePassword456!"
    user = _create_user(isolated_db, password=old_password)

    captured_tokens: list[str] = []

    def _capture_email(**kwargs):
        captured_tokens.append(kwargs["raw_token"])

    with patch(
        "app.services.password_reset_service.send_password_reset_email",
        side_effect=_capture_email,
    ):
        forgot_res = api_client.post("/auth/forgot-password", json={"email": user.email})
    assert forgot_res.status_code == 200
    assert len(captured_tokens) == 1
    raw_token = captured_tokens[0]

    # Reset password with valid token
    reset_res = api_client.post(
        "/auth/reset-password",
        json={"token": raw_token, "new_password": new_password},
    )
    assert reset_res.status_code == 200
    assert "successfully" in reset_res.json()["message"].lower()

    # Verify stored hash uses existing Scrypt format
    isolated_db.refresh(user)
    assert user.password_hash is not None
    assert user.password_hash.startswith("scrypt$")
    assert verify_password(new_password, user.password_hash) is True
    assert verify_password(old_password, user.password_hash) is False

    # Existing login works with new password
    login_new = api_client.post(
        "/auth/login",
        json={"email": user.email, "password": new_password},
    )
    assert login_new.status_code == 200
    assert login_new.json()["email"] == user.email
    assert settings.session_cookie_name in login_new.cookies

    # Existing login rejects old password
    login_old = api_client.post(
        "/auth/login",
        json={"email": user.email, "password": old_password},
    )
    assert login_old.status_code == 401

    # Reusing the same reset token must fail
    reuse_res = api_client.post(
        "/auth/reset-password",
        json={"token": raw_token, "new_password": "AnotherPassword789!"},
    )
    assert reuse_res.status_code == 400
    assert "already been used" in reuse_res.json()["detail"].lower()


def test_new_reset_token_invalidates_previous_outstanding_tokens(
    api_client: TestClient,
    isolated_db: Session,
    smtp_configured,
):
    user = _create_user(isolated_db)
    tokens: list[str] = []

    with patch(
        "app.services.password_reset_service.send_password_reset_email",
        side_effect=lambda **kw: tokens.append(kw["raw_token"]),
    ):
        assert api_client.post("/auth/forgot-password", json={"email": user.email}).status_code == 200
        assert api_client.post("/auth/forgot-password", json={"email": user.email}).status_code == 200

    assert len(tokens) == 2
    first_token, second_token = tokens

    # First token was invalidated when second was issued
    res_first = api_client.post(
        "/auth/reset-password",
        json={"token": first_token, "new_password": "UpdatedPassword123!"},
    )
    assert res_first.status_code == 400

    # Second token still works
    res_second = api_client.post(
        "/auth/reset-password",
        json={"token": second_token, "new_password": "UpdatedPassword123!"},
    )
    assert res_second.status_code == 200


def test_reset_password_rejects_invalid_expired_and_weak_inputs(
    api_client: TestClient,
    isolated_db: Session,
):
    user = _create_user(isolated_db)

    # 1. Invalid token
    res_invalid = api_client.post(
        "/auth/reset-password",
        json={"token": "completely-invalid-token-value", "new_password": "ValidPassword123!"},
    )
    assert res_invalid.status_code == 400

    # 2. Expired token
    expired_raw = "expired-token-" + uuid4().hex
    expired_record = PasswordResetToken(
        user_id=user.user_id,
        token_hash=hash_reset_token(expired_raw),
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    isolated_db.add(expired_record)
    isolated_db.commit()

    res_expired = api_client.post(
        "/auth/reset-password",
        json={"token": expired_raw, "new_password": "ValidPassword123!"},
    )
    assert res_expired.status_code == 400
    assert "expired" in res_expired.json()["detail"].lower()

    # 3. Weak password (< 8 chars)
    res_short = api_client.post(
        "/auth/reset-password",
        json={"token": expired_raw, "new_password": "short"},
    )
    assert res_short.status_code == 422

    # 4. Whitespace-only password
    res_spaces = api_client.post(
        "/auth/reset-password",
        json={"token": expired_raw, "new_password": "        "},
    )
    assert res_spaces.status_code == 422


def test_reset_url_uses_only_configured_frontend_url_and_email_template_contains_warnings():
    with patch.object(settings, "frontend_url", "https://devtrace.example.com/"):
        url = build_password_reset_url("tok_abc+123/xyz")

    parsed = urlsplit(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "devtrace.example.com"
    assert parsed.path == "/reset-password"
    assert parse_qs(parsed.query)["token"] == ["tok_abc+123/xyz"]

    subject, text_body, html_body = render_password_reset_email(
        recipient_name="Harsha <Admin>",
        reset_url=url,
        expires_in_minutes=30,
    )
    assert "DevTrace" in subject
    assert url in text_body
    assert "30 minutes" in text_body
    assert "ignore this email" in text_body.lower()
    assert "Harsha &lt;Admin&gt;" in html_body
    assert "DevTrace" in html_body

    # Reject non-HTTP(S) FRONTEND_URL to prevent javascript:/open-redirect URLs
    with patch.object(settings, "frontend_url", "javascript:alert(1)"):
        with pytest.raises(EmailDeliveryError):
            build_password_reset_url("tok_abc")


def test_email_service_sends_over_smtp_with_starttls(smtp_configured):
    mock_smtp_instance = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_instance

    with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm):
        send_password_reset_email(
            to_email="user@example.com",
            recipient_name="Test User",
            raw_token="raw_token_example_1234567890",
            expires_in_minutes=30,
        )

    mock_smtp_instance.ehlo.assert_called()
    mock_smtp_instance.starttls.assert_called_once()
    mock_smtp_instance.login.assert_called_once_with("mailer", "super-secret-smtp-pass")
    mock_smtp_instance.send_message.assert_called_once()
    sent_msg = mock_smtp_instance.send_message.call_args[0][0]
    assert sent_msg["To"] == "user@example.com"
    assert sent_msg["From"] == "no-reply@devtrace.test"
    assert "raw_token_example_1234567890" in sent_msg.as_string()


def test_existing_auth_protection_unchanged(api_client: TestClient):
    res = api_client.get("/auth/me")
    assert res.status_code == 401
