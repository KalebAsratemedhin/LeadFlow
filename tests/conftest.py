import base64
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from recruit_intake.classifier import ClassificationResult
from recruit_intake.config import Settings, get_settings
from recruit_intake.db import Base, Database
from recruit_intake.main import create_app
from recruit_intake.schemas import Classification, NormalizedInquiry
from recruit_intake.services import Services

ADMIN_TOKEN = "test-admin-token"
SERVICE_KEY = "test-service-key"
FORM_SECRET = "test-form-secret"
SVC = {"X-API-Key": SERVICE_KEY}


def classification(**overrides: Any) -> Classification:
    base = dict(
        type="employer",
        confidence=0.95,
        reasoning="Company hiring",
        name=None,
        company=None,
        role="Forklift Driver",
        urgency="medium",
        urgency_reason="Real vacancy, no deadline",
        email=None,
        phone=None,
        location=None,
        summary="Needs forklift drivers.",
        draft_reply="Thanks for getting in touch. Could we book a 15-minute call?\n\nThe team",
    )
    return Classification(**{**base, **overrides})


class FakeClassifier:
    """Canned classification chosen by a keyword in the message body; can be told to fail."""

    def __init__(self) -> None:
        self.calls: list[NormalizedInquiry] = []
        self.fail_with: Exception | None = None
        self.rules = [
            ("URGENT", classification(urgency="high", urgency_reason="Needs staff Monday")),
            ("CV", classification(type="candidate", role="Warehouse Operative")),
            ("SEO", classification(type="spam", urgency="low", draft_reply=None)),
            ("invoice", classification(type="candidate", confidence=0.3)),
        ]

    async def classify(self, inquiry: NormalizedInquiry) -> ClassificationResult:
        self.calls.append(inquiry)
        if self.fail_with:
            raise self.fail_with
        result = next((c for key, c in self.rules if key in inquiry.body), classification())
        return ClassificationResult(classification=result, model="fake-model")


class FakeN8n:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.routed: list[dict[str, Any]] = []
        self.fail: str | None = None

    async def send_reply(self, **kw: Any) -> dict[str, Any]:
        if self.fail:
            raise RuntimeError(self.fail)
        self.sent.append(kw)
        return {"ok": True}

    async def route(self, plan: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError(self.fail)
        self.routed.append(plan)

    async def close(self) -> None: ...


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        public_base_url="https://intake.example",
        callback_base_url="http://intake:8000",
        service_api_key=SecretStr(SERVICE_KEY),
        admin_token=SecretStr(ADMIN_TOKEN),
        webform_secret=SecretStr(FORM_SECRET),
        inbox_address="hello@agency.example",
        hubspot_pipeline_id="recruitment",
        hubspot_deal_stage_id="new",
    )


@pytest.fixture
async def database(settings):
    db = Database(settings.database_url)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield db
    await db.dispose()


@pytest.fixture
def services(settings) -> Services:
    return Services(settings=settings, classifier=FakeClassifier(), n8n=FakeN8n())  # type: ignore[arg-type]


@pytest.fixture
async def app(settings, services, database):
    application = create_app(settings, services, database)
    application.dependency_overrides[get_settings] = lambda: settings
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


def basic_auth(user: str = "sam", token: str = ADMIN_TOKEN) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()}


async def submit_form(client, **fields: str) -> httpx.Response:
    return await client.post("/v1/intake/webform", json={"form": fields, "secret": FORM_SECRET}, headers=SVC)
