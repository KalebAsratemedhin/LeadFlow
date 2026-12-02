"""Endpoints called by the n8n workflows. All require `X-API-Key: SERVICE_API_KEY`."""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ..intake import IntakeFailed, intake
from ..integrations.gmail import parse_gmail
from ..integrations.webform import EmptySubmission, normalize_webform
from ..integrations.whatsapp import parse_whatsapp
from ..models import FailedRun, Inquiry, InquiryStatus
from ..schemas import NormalizedInquiry
from ..security import SettingsDep, require_service, secrets_match
from .deps import ServicesDep, Session

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["n8n"], dependencies=[Depends(require_service)])


class Plans(BaseModel):
    """One routing plan per inquiry. n8n splits `items` and runs "Route inquiry" for each."""

    items: list[dict[str, Any]]


async def _run(session: Session, services: ServicesDep, inquiries: list[NormalizedInquiry]) -> Plans:
    items, failures = [], []
    for inq in inquiries:
        try:
            items.append(await intake(session, services.classifier, services.settings, inq))
        except IntakeFailed as exc:
            failures.append({"inquiry_id": exc.inquiry_id, "error": str(exc)})
    if failures:
        # Non-2xx makes n8n retry the node and, after its retries, run the error workflow.
        # Already-classified messages in the same batch are not classified again on retry.
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, {"message": "Classification failed", "failures": failures}
        )
    return Plans(items=items)


class WebformIn(BaseModel):
    form: dict[str, Any] = Field(description="The submitted form fields (n8n: $json.body)")
    secret: str | None = Field(
        None, description="The form's ?secret= query parameter (n8n: $json.query.secret)"
    )


@router.post("/intake/webform")
async def intake_webform(
    body: WebformIn, session: Session, services: ServicesDep, settings: SettingsDep
) -> Plans:
    if not secrets_match(body.secret or "", settings.webform_secret.get_secret_value()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid form secret")
    try:
        inquiry = normalize_webform(body.form)
    except EmptySubmission as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return await _run(session, services, [inquiry])


@router.post("/intake/gmail")
async def intake_gmail(
    body: dict[str, Any], session: Session, services: ServicesDep, settings: SettingsDep
) -> Plans:
    """Body: one item from n8n's Gmail Trigger with "Simplify" turned off."""
    try:
        inquiry = parse_gmail(body, own_address=settings.inbox_address)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return await _run(session, services, [inquiry] if inquiry else [])


@router.post("/intake/whatsapp")
async def intake_whatsapp(body: dict[str, Any], session: Session, services: ServicesDep) -> Plans:
    """Body: one item from n8n's WhatsApp Trigger (a webhook `change.value`), or a full webhook payload."""
    return await _run(session, services, parse_whatsapp(body))


class RoutedIn(BaseModel):
    contact_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    execution_id: str | None = None


@router.post("/inquiries/{inquiry_id}/routed")
async def mark_routed(inquiry_id: int, body: RoutedIn, session: Session) -> dict[str, Any]:
    """Called by "Route inquiry" after HubSpot is updated. Later redeliveries of the message are skipped."""
    row = await session.get(Inquiry, inquiry_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Inquiry not found")
    row.hubspot_contact_id = body.contact_id or row.hubspot_contact_id
    row.hubspot_company_id = body.company_id or row.hubspot_company_id
    row.hubspot_deal_id = body.deal_id or row.hubspot_deal_id
    row.n8n_execution_id = body.execution_id or row.n8n_execution_id
    row.status = InquiryStatus.ROUTED
    row.routed_at = datetime.now(UTC)
    await session.commit()
    return {"ok": True}


class N8nErrorIn(BaseModel):
    """The item n8n's Error Trigger emits, forwarded as-is."""

    execution: dict[str, Any] = Field(default_factory=dict)
    workflow: dict[str, Any] = Field(default_factory=dict)
    trigger: dict[str, Any] | None = None
    inquiry_id: int | None = None


@router.post("/failures", status_code=status.HTTP_201_CREATED)
async def log_failure(body: N8nErrorIn, session: Session) -> dict[str, int]:
    execution, workflow = body.execution, body.workflow
    error = execution.get("error") or (body.trigger or {}).get("error") or {}
    inquiry_id = body.inquiry_id
    if inquiry_id is not None and await session.get(Inquiry, inquiry_id) is None:
        inquiry_id = None
    run = FailedRun(
        origin="n8n",
        inquiry_id=inquiry_id,
        workflow_name=workflow.get("name"),
        execution_id=str(execution["id"]) if execution.get("id") is not None else None,
        execution_url=execution.get("url"),
        step=execution.get("lastNodeExecuted") or (error.get("node") or {}).get("name"),
        error_message=(error.get("message") or "Unknown n8n error")[:4000],
        detail={"description": error.get("description"), "stack": (error.get("stack") or "")[-4000:]},
    )
    session.add(run)
    await session.commit()
    log.warning("n8n failure logged: %s / %s: %s", run.workflow_name, run.step, run.error_message)
    return {"id": run.id}
