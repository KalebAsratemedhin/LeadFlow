"""Admin dashboard accounts: password hashing, sessions, and the seed account.

Passwords use scrypt from the standard library (no extra dependency). Sessions are random
tokens in an HttpOnly cookie; the database keeps only their SHA-256, so a database leak does
not hand out live sessions.
"""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AdminSession, AdminUser

_N, _R, _P = 2**14, 8, 1
MIN_PASSWORD_LENGTH = 10


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except ValueError:
        return False
    return hmac.compare_digest(got, expected)


# A hash to check against when the email is unknown, so timing doesn't reveal which emails exist.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def authenticate(session: AsyncSession, email: str, password: str) -> AdminUser | None:
    user = await session.scalar(select(AdminUser).where(AdminUser.email == email.strip().lower()))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.password_hash) or not user.is_active:
        return None
    return user


async def start_session(session: AsyncSession, user: AdminUser, days: int) -> str:
    """Returns the cookie token."""
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    await session.execute(delete(AdminSession).where(AdminSession.expires_at < now))
    session.add(
        AdminSession(token_hash=_token_hash(token), user_id=user.id, expires_at=now + timedelta(days=days))
    )
    user.last_login_at = now
    await session.commit()
    return token


async def user_for_token(session: AsyncSession, token: str) -> AdminUser | None:
    row = await session.scalar(select(AdminSession).where(AdminSession.token_hash == _token_hash(token)))
    if row is None or _aware(row.expires_at) < datetime.now(UTC) or not row.user.is_active:
        return None
    return row.user


async def end_session(session: AsyncSession, token: str) -> None:
    await session.execute(delete(AdminSession).where(AdminSession.token_hash == _token_hash(token)))
    await session.commit()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


async def upsert_user(
    session: AsyncSession, email: str, password: str, name: str | None = None, *, reset_password: bool = True
) -> tuple[AdminUser, bool]:
    """Create the user, or update an existing one. Returns (user, created)."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    email = email.strip().lower()
    user = await session.scalar(select(AdminUser).where(AdminUser.email == email))
    created = user is None
    if user is None:
        user = AdminUser(email=email, name=name or email.split("@")[0], password_hash=hash_password(password))
        session.add(user)
    else:
        if name:
            user.name = name
        if reset_password:
            user.password_hash = hash_password(password)
            await session.execute(delete(AdminSession).where(AdminSession.user_id == user.id))
        user.is_active = True
    await session.commit()
    return user, created
