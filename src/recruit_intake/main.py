import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from .api import admin, review, v1
from .config import Settings, get_settings
from .db import Database
from .services import Services, build_services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("recruit_intake")


def warn_missing_config(s: Settings) -> None:
    checks = {
        "SERVICE_API_KEY (n8n cannot call the service)": s.service_api_key,
        "ADMIN_TOKEN (review page and API are locked)": s.admin_token,
        "WEBFORM_SECRET (web form submissions are rejected)": s.webform_secret,
        "N8N_WEBHOOK_SECRET (cannot send replies or route reviewed inquiries)": s.n8n_webhook_secret,
    }
    if s.ai_provider == "gemini":
        checks["GEMINI_API_KEY (every inquiry will fail at classify)"] = s.gemini_api_key
    else:
        log.warning("AI_PROVIDER=stub: using the keyword stub classifier, not Gemini")
    for name, value in checks.items():
        if not value.get_secret_value():
            log.warning("Not configured: %s", name)


def create_app(
    settings: Settings | None = None,
    services: Services | None = None,
    database: Database | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if services is None:
            warn_missing_config(settings)
        db = database or Database(settings.database_url)
        svc = services or build_services(settings)
        app.state.sessionmaker = db.sessionmaker
        app.state.services = svc
        try:
            yield
        finally:
            await svc.close()
            if database is None:
                await db.dispose()

    app = FastAPI(
        title="Recruitment inquiry intake",
        version="0.2.0",
        description="Classification, dedupe, draft review and failure log for the n8n intake workflows.",
        lifespan=lifespan,
    )
    app.include_router(v1.router)
    app.include_router(admin.router)
    app.include_router(review.router)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        try:
            async with app.state.sessionmaker() as session:
                await session.execute(text("SELECT 1"))
        except Exception as exc:
            raise HTTPException(503, "database unavailable") from exc
        return {"status": "ok"}

    return app


app = create_app()
