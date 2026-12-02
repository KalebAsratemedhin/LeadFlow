from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]  # backend/: holds .env


def asyncpg_url(url: str) -> str:
    """Accept a Postgres URL as hosts give it (Neon, Render, Heroku...) and make it work with asyncpg.

    postgres:// and postgresql:// become postgresql+asyncpg://. libpq's sslmode=... becomes asyncpg's
    ssl=... (asyncpg rejects sslmode), and channel_binding is dropped (asyncpg negotiates it itself).
    Other URLs (e.g. SQLite in tests) are returned unchanged.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql", "postgresql+asyncpg"):
        return url
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            query.append(("ssl", value))
        elif key != "channel_binding":
            query.append((key, value))
    return urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(query), parts.fragment))


class Settings(BaseSettings):
    """All configuration comes from environment variables (or .env). See .env.example.

    Channel, HubSpot and Slack credentials are NOT here: they live in n8n.
    """

    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # Any Postgres URL: a host's postgresql://...?sslmode=require works as given (see asyncpg_url).
    database_url: str = "postgresql+asyncpg://intake:intake@localhost:5432/intake"
    # How browsers reach this service.
    public_base_url: str = "http://localhost:8000"
    # How browsers reach the admin dashboard (Next.js app): Slack links, and the only origin
    # allowed to make cookie-authenticated changes. https:// also makes the session cookie Secure.
    dashboard_url: str = "http://localhost:3000"
    # How n8n reaches this service, if different (e.g. a Docker network name). Defaults to public_base_url.
    callback_base_url: str = ""

    # n8n -> service: sent by n8n as the X-API-Key header (n8n credential "Intake service").
    service_api_key: SecretStr = SecretStr("")
    # Optional: lets scripts call /api with `Authorization: Bearer <ADMIN_TOKEN>`.
    admin_token: SecretStr = SecretStr("")
    # Admin dashboard sign-in. The seed account is created at startup (`recruit-intake seed-admin`)
    # if it doesn't exist yet; its password is never overwritten by later runs.
    admin_seed_email: str = ""
    admin_seed_password: SecretStr = SecretStr("")
    admin_seed_name: str = "Admin"
    session_days: int = 14
    # Website form: the form posts to n8n with ?secret=...; n8n forwards it and this service checks it.
    webform_secret: SecretStr = SecretStr("")
    # The shared inbox's own Gmail address: mail from it is ignored.
    inbox_address: str = ""

    # service -> n8n: webhook URLs of the "Send reply" and "Route inquiry" workflows, and the
    # X-Intake-Secret header they require (n8n credential "Intake callback").
    n8n_send_reply_url: str = "http://localhost:5678/webhook/intake/send-reply"
    n8n_route_url: str = "http://localhost:5678/webhook/intake/route"
    n8n_webhook_secret: SecretStr = SecretStr("")
    n8n_base_url: str = "http://localhost:5678"  # for "open execution" links

    # AI. "stub" is a keyword heuristic for local development without an API key.
    ai_provider: Literal["gemini", "stub"] = "gemini"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.8-flash"
    review_confidence_threshold: float = 0.6

    # HubSpot payloads built for n8n (the token itself is an n8n credential).
    hubspot_api_base: str = "https://api.hubapi.com"
    hubspot_portal_id: str = ""
    hubspot_pipeline_id: str = "default"
    hubspot_deal_stage_id: str = "appointmentscheduled"
    hubspot_contact_type_property: str = ""

    @field_validator("database_url")
    @classmethod
    def _asyncpg(cls, value: str) -> str:
        return asyncpg_url(value)


@lru_cache
def get_settings() -> Settings:
    return Settings()
