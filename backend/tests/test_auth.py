"""Authentication, session cookie, protected routes, and rate limiting tests."""

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.security import SESSION_COOKIE_NAME, hash_password, verify_password
from tests.conftest import MockTelegramProvider


def test_password_hashing_and_verification():
    hashed = hash_password("MyStrongPass!2026")
    assert hashed.startswith("scrypt:")
    assert "$" not in hashed
    assert verify_password("MyStrongPass!2026", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("anything", "invalid-format") is False
    # Legacy $-delimited hash compatibility
    legacy = hashed.replace(":", "$")
    assert verify_password("MyStrongPass!2026", legacy) is True


async def test_login_logout_protected_endpoints_and_rate_limit(test_settings: Settings):
    test_settings.login_rate_limit_attempts = 3
    tg = MockTelegramProvider()
    app = create_app(settings=test_settings, telegram_provider=tg)

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated calls must fail
            assert (await client.get("/api/auth/me")).status_code == 401
            assert (await client.get("/api/library")).status_code == 401
            assert (await client.get("/api/songs/1/stream")).status_code == 401
            # Health check stays open
            assert (await client.get("/api/health")).status_code == 200

            # Bad login increments rate limiter
            for _ in range(3):
                r = await client.post(
                    "/api/auth/login",
                    json={"username": "testuser", "password": "wrong"},
                )
                assert r.status_code == 401

            # 4th attempt is rate-limited
            r_limited = await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )
            assert r_limited.status_code == 429
            assert "Retry-After" in r_limited.headers

            # Clear limiter from another IP simulation and log in cleanly
            r_ok = await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
                headers={"X-Forwarded-For": "10.0.0.55"},
            )
            assert r_ok.status_code == 200
            assert SESSION_COOKIE_NAME in r_ok.cookies

            me = await client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json()["username"] == "testuser"

            # Logout clears cookie
            r_out = await client.post("/api/auth/logout")
            assert r_out.status_code == 200
            assert (await client.get("/api/auth/me")).status_code == 401
