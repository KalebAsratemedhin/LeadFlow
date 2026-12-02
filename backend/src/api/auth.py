"""Admin dashboard sign-in: session cookie for admin_users accounts."""

import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request, Response, status

from ..accounts import authenticate, end_session, start_session
from ..schemas import LoginIn, UserOut
from ..security import SESSION_COOKIE, CurrentUser, SettingsDep, check_origin
from .deps import Session

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Simple in-process brake on password guessing: 10 failures per 15 minutes per client and email.
_WINDOW, _MAX_FAILURES = 15 * 60, 10
_failures: dict[str, deque[float]] = defaultdict(deque)


def _too_many(key: str) -> bool:
    q, now = _failures[key], time.monotonic()
    while q and now - q[0] > _WINDOW:
        q.popleft()
    return len(q) >= _MAX_FAILURES


@router.post("/login")
async def login(
    body: LoginIn, request: Request, response: Response, session: Session, settings: SettingsDep
) -> UserOut:
    check_origin(request, settings)
    key = f"{request.client.host if request.client else '?'}|{body.email.strip().lower()}"
    if _too_many(key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again in 15 minutes.")
    user = await authenticate(session, body.email, body.password)
    if user is None:
        _failures[key].append(time.monotonic())
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    _failures.pop(key, None)
    token = await start_session(session, user, settings.session_days)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.dashboard_url.startswith("https://"),
        path="/",
    )
    return UserOut.model_validate(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: Session, settings: SettingsDep) -> None:
    check_origin(request, settings)
    if token := request.cookies.get(SESSION_COOKIE):
        await end_session(session, token)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
