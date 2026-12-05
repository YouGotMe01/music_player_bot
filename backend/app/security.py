"""Authentication, password hashing, signed HTTP-only cookies, and login rate limiting."""

from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import hmac
import secrets
import time
from typing import Deque, Dict, Optional

from fastapi import Cookie, Depends, HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import Settings, get_settings

SESSION_COOKIE_NAME = "tm_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1


def hash_password(password: str) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
    )
    return f"scrypt:{_SCRYPT_N}:{_SCRYPT_R}:{_SCRYPT_P}:{salt.hex()}:{dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash (colon or dollar delimited)."""
    if not stored_hash or not password:
        return False
    sep = ":" if stored_hash.startswith("scrypt:") else "$"
    parts = stored_hash.split(sep)
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False

    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=len(expected),
    )
    return hmac.compare_digest(dk, expected)


class SessionTokenManager:
    """Creates and verifies signed session tokens for HTTP-only cookies."""

    def __init__(self, secret_key: str, max_age_seconds: int) -> None:
        self.serializer = URLSafeTimedSerializer(secret_key, salt="tm-auth-session")
        self.max_age_seconds = max_age_seconds

    def create_token(self, username: str) -> str:
        return self.serializer.dumps({"sub": username})

    def verify_token(self, token: str) -> Optional[str]:
        if not token:
            return None
        try:
            payload = self.serializer.loads(token, max_age=self.max_age_seconds)
            username = payload.get("sub")
            return str(username) if username else None
        except (BadSignature, SignatureExpired):
            return None


class LoginRateLimiter:
    """In-memory sliding-window rate limiter for login attempts by client IP."""

    def __init__(self, max_attempts: int = 10, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> None:
        dq = self._attempts[key]
        cutoff = now - self.window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()

    def check_allowed(self, key: str) -> None:
        now = time.monotonic()
        self._prune(key, now)
        dq = self._attempts[key]
        if len(dq) >= self.max_attempts:
            retry_after = max(1, int(self.window_seconds - (now - dq[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        self._prune(key, now)
        self._attempts[key].append(now)

    def reset(self, key: str) -> None:
        self._attempts.pop(key, None)


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def require_current_user(
    request: Request,
    tm_session: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    settings: Settings = Depends(get_settings),
) -> str:
    """FastAPI dependency protecting API and streaming routes."""
    token_mgr: SessionTokenManager = request.app.state.token_manager
    username = token_mgr.verify_token(tm_session or "")
    if not username or not hmac.compare_digest(username, settings.app_username):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return username
