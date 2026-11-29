"""
app/services/password_reset_service.py

Secure password recovery business logic:
- Cryptographically random single-use tokens (256-bit entropy).
- SHA-256 token hashing at rest (raw tokens are never stored or logged).
- Sliding-window rate limiting by email and client IP (applied before user
  lookup to avoid account enumeration).
- Atomic password update using the existing Scrypt password hasher and
  invalidation of all outstanding reset tokens for the user.
"""

from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import secrets
import threading
import time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.models.entities import PasswordResetToken, User
from app.services.email_service import (
    EmailDeliveryError,
    EmailNotConfiguredError,
    is_smtp_configured,
    send_password_reset_email,
)

logger = logging.getLogger(__name__)


class PasswordResetError(Exception):
    """Base exception for password recovery failures."""


class PasswordResetRateLimitError(PasswordResetError):
    """Raised when too many reset requests are received in the current window."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__("Too many password reset requests. Please try again later.")


class InvalidResetTokenError(PasswordResetError):
    """Raised when a supplied reset token does not match a valid record."""


class ExpiredResetTokenError(PasswordResetError):
    """Raised when a reset token has passed its expiration timestamp."""


class UsedResetTokenError(PasswordResetError):
    """Raised when a reset token was already consumed or superseded."""


def generate_reset_token() -> str:
    """Generate a URL-safe random token with 256 bits of entropy."""
    return secrets.token_urlsafe(32)


def hash_reset_token(raw_token: str) -> str:
    """Compute the SHA-256 hex digest (64 chars) of a raw reset token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by bucket string."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float, window_seconds: int) -> deque[float]:
        cutoff = now - window_seconds
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._buckets[key] = bucket
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check_and_record(
        self,
        *,
        email: str,
        client_ip: str | None,
        window_seconds: int,
        email_max: int,
        ip_max: int,
    ) -> int | None:
        """
        Check limits for both normalized email and client IP.

        Returns retry_after_seconds if either limit is exceeded, else records
        the attempt and returns None.
        """
        now = time.monotonic()
        email_key = f"email:{email}"
        ip_key = f"ip:{client_ip}" if client_ip else None

        with self._lock:
            email_bucket = self._prune(email_key, now, window_seconds)
            if len(email_bucket) >= email_max:
                retry_after = int(window_seconds - (now - email_bucket[0])) + 1
                return max(1, retry_after)

            ip_bucket = None
            if ip_key is not None:
                ip_bucket = self._prune(ip_key, now, window_seconds)
                if len(ip_bucket) >= ip_max:
                    retry_after = int(window_seconds - (now - ip_bucket[0])) + 1
                    return max(1, retry_after)

            email_bucket.append(now)
            if ip_bucket is not None:
                ip_bucket.append(now)
            return None

    def reset(self) -> None:
        """Clear all recorded rate-limit buckets (intended for tests)."""
        with self._lock:
            self._buckets.clear()


password_reset_rate_limiter = SlidingWindowRateLimiter()


def request_password_reset(
    db: Session,
    *,
    email: str,
    client_ip: str | None = None,
) -> None:
    """
    Process a forgot-password request securely.

    - Applies rate limiting before user lookup so registered and unregistered
      emails behave identically.
    - Verifies SMTP configuration before user lookup so unconfigured servers
      fail consistently without leaking account existence.
    - For existing accounts, invalidates previous unused tokens, persists only
      the SHA-256 hash of a new token, and sends the reset email.
    - Rolls back the database transaction if email delivery fails.
    """
    normalized_email = email.strip().lower()

    retry_after = password_reset_rate_limiter.check_and_record(
        email=normalized_email,
        client_ip=client_ip,
        window_seconds=settings.password_reset_rate_limit_window_seconds,
        email_max=settings.password_reset_rate_limit_email_max,
        ip_max=settings.password_reset_rate_limit_ip_max,
    )
    if retry_after is not None:
        raise PasswordResetRateLimitError(retry_after)

    if not is_smtp_configured():
        logger.warning("Forgot-password request rejected because SMTP is not configured.")
        raise EmailNotConfiguredError(
            "Password reset email delivery is not configured on the server."
        )

    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None:
        return

    raw_token = generate_reset_token()
    token_hash = hash_reset_token(raw_token)
    now = datetime.now(timezone.utc)
    expires_in_minutes = settings.password_reset_token_expire_minutes
    expires_at = now + timedelta(minutes=expires_in_minutes)

    try:
        db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.user_id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        token_record = PasswordResetToken(
            user_id=user.user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db.add(token_record)
        db.flush()

        send_password_reset_email(
            to_email=user.email,
            recipient_name=user.name,
            raw_token=raw_token,
            expires_in_minutes=expires_in_minutes,
        )
        db.commit()
    except EmailDeliveryError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def reset_password_with_token(
    db: Session,
    *,
    raw_token: str,
    new_password: str,
) -> User:
    """
    Validate a one-time reset token and update the user's password atomically.

    Uses the application's existing Scrypt password hasher, marks the token as
    used, and invalidates any other outstanding reset tokens for the user.
    """
    cleaned_token = raw_token.strip()
    if not cleaned_token:
        raise InvalidResetTokenError("Invalid password reset token.")

    token_hash = hash_reset_token(cleaned_token)
    now = datetime.now(timezone.utc)

    token_record = db.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )
    if token_record is None:
        raise InvalidResetTokenError("Invalid password reset token.")

    if token_record.used_at is not None:
        raise UsedResetTokenError(
            "This password reset link has already been used. Please request a new one."
        )

    expires_at = token_record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        raise ExpiredResetTokenError(
            "This password reset link has expired. Please request a new one."
        )

    user = db.scalar(select(User).where(User.user_id == token_record.user_id))
    if user is None:
        raise InvalidResetTokenError("Invalid password reset token.")

    user.password_hash = hash_password(new_password)
    token_record.used_at = now
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.user_id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    db.commit()
    db.refresh(user)
    return user
