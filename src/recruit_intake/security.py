"""Authentication.

- n8n -> service (/v1): `X-API-Key: SERVICE_API_KEY` (n8n credential "Intake service").
- Reviewers (/review, /api): HTTP Basic, username = their name, password = ADMIN_TOKEN. Works in a
  browser and records who approved each reply. Scripts can use `Authorization: Bearer ADMIN_TOKEN`.
"""

import base64
import binascii
import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from .config import Settings, get_settings

SettingsDep = Annotated[Settings, Depends(get_settings)]


def secrets_match(given: str, expected: str) -> bool:
    return bool(given) and bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def require_service(request: Request, settings: SettingsDep) -> None:
    if not secrets_match(request.headers.get("x-api-key", ""), settings.service_api_key.get_secret_value()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing X-API-Key")


def require_reviewer(request: Request, settings: SettingsDep) -> str:
    """Returns the reviewer's name."""
    token = settings.admin_token.get_secret_value()
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and secrets_match(value, token):
        return "api"
    if scheme.lower() == "basic":
        try:
            user, _, password = base64.b64decode(value).decode().partition(":")
        except (ValueError, binascii.Error):
            user = password = ""
        if user and secrets_match(password, token):
            return user
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Authentication required",
        headers={"WWW-Authenticate": 'Basic realm="inquiry review"'},
    )


Reviewer = Annotated[str, Depends(require_reviewer)]
