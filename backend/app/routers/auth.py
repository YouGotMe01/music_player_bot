"""Authentication endpoints: login, logout, and current user."""

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.config import Settings, get_settings
from app.schemas import AuthUserResponse, LoginRequest
from app.security import (
    LoginRateLimiter,
    SESSION_COOKIE_NAME,
    SessionTokenManager,
    get_client_ip,
    require_current_user,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=AuthUserResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
):
    rate_limiter: LoginRateLimiter = request.app.state.rate_limiter
    client_ip = get_client_ip(request)
    rate_limiter.check_allowed(client_ip)

    if not settings.app_password_hash:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="APP_PASSWORD_HASH is not configured on the server.",
        )

    username_ok = hmac.compare_digest(payload.username, settings.app_username)
    password_ok = verify_password(payload.password, settings.app_password_hash)
    if not (username_ok and password_ok):
        rate_limiter.record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    rate_limiter.reset(client_ip)
    token_mgr: SessionTokenManager = request.app.state.token_manager
    token = token_mgr.create_token(settings.app_username)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_expire_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return AuthUserResponse(username=settings.app_username, authenticated=True)


@router.post("/logout")
async def logout(response: Response, settings: Settings = Depends(get_settings)):
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"authenticated": False}


@router.get("/me", response_model=AuthUserResponse)
async def me(username: str = Depends(require_current_user)):
    return AuthUserResponse(username=username, authenticated=True)
