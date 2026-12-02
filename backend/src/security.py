"""Authentication.

- n8n -> service (/v1): `X-API-Key: SERVICE_API_KEY` (n8n credential "Intake service").
- Admin dashboard (/api): a session cookie from POST /api/auth/login (admin_users accounts).
  State-changing requests must also come from the dashboard's origin (CSRF guard).
- Scripts (/api): `Authorization: Bearer ADMIN_TOKEN`, recorded as reviewer "api".
"""

import hmac
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status

from .accounts import user_for_token
from .api.deps import Session
from .config import Settings, get_settings
from .models import AdminUser

SettingsDep = Annotated[Settings, Depends(get_settings)]
SESSION_COOKIE = "intake_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def secrets_match(given: str, expected: str) -> bool:
    return bool(given) and bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def require_service(request: Request, settings: SettingsDep) -> None:
    if not secrets_match(request.headers.get("x-api-key", ""), settings.service_api_key.get_secret_value()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing X-API-Key")


def check_origin(request: Request, settings: Settings) -> None:
    """Cookies are sent automatically, so a cookie-authenticated write must come from the dashboard."""
    if request.method in SAFE_METHODS:
        return
    origin = request.headers.get("origin") or request.headers.get("referer")
    allowed = {urlsplit(settings.dashboard_url).netloc, request.headers.get("host")}
    if not origin or urlsplit(origin).netloc not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-origin request blocked")


async def current_user(request: Request, session: Session, settings: SettingsDep) -> AdminUser:
    token = request.cookies.get(SESSION_COOKIE)
    user = await user_for_token(session, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    check_origin(request, settings)
    return user


async def require_reviewer(request: Request, session: Session, settings: SettingsDep) -> str:
    """Returns the name recorded on approvals: the signed-in user's name, or "api" for the bearer token."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        if secrets_match(value, settings.admin_token.get_secret_value()):
            return "api"
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid bearer token")
    return (await current_user(request, session, settings)).name


Reviewer = Annotated[str, Depends(require_reviewer)]
CurrentUser = Annotated[AdminUser, Depends(current_user)]
