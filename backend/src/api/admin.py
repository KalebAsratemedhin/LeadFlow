"""Admin dashboard API (JSON). Every route needs a signed-in user or the ADMIN_TOKEN bearer (security.py)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from ..intake import ActionError, get_inquiry, resolve_review, retry_inquiry
from ..models import Draft, DraftStatus, FailedRun, Inquiry, InquiryStatus
from ..replies import SendError, send_draft
from ..schemas import DraftOut, DraftUpdate, FailedRunOut, InquiryOut, Meta, Stats
from ..security import Reviewer, require_reviewer
from .deps import ServicesDep, Session

router = APIRouter(prefix="/api", tags=["admin"], dependencies=[Depends(require_reviewer)])

DRAFT_OPEN = (DraftStatus.PENDING, DraftStatus.SEND_FAILED)


async def _draft(session: Session, draft_id: int) -> Draft:
    if (draft := await session.get(Draft, draft_id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    return draft


async def _inquiry(session: Session, inquiry_id: int) -> Inquiry:
    if (row := await get_inquiry(session, inquiry_id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Inquiry not found")
    return row


async def _fresh(session: Session, inquiry_id: int) -> InquiryOut:
    """Reload after an action (it may have added a draft) so the response is complete."""
    row = await session.scalar(
        select(Inquiry)
        .options(selectinload(Inquiry.draft))
        .where(Inquiry.id == inquiry_id)
        .execution_options(populate_existing=True)
    )
    return InquiryOut.model_validate(row)


# ---------------------------------------------------------------- drafts


@router.get("/drafts")
async def list_drafts(
    session: Session, status_: Annotated[DraftStatus | None, Query(alias="status")] = DraftStatus.PENDING
) -> list[DraftOut]:
    query = select(Draft).order_by(Draft.created_at.desc()).limit(200)
    if status_ is not None:
        query = query.where(Draft.status == status_)
    return [DraftOut.model_validate(d) for d in await session.scalars(query)]


@router.patch("/drafts/{draft_id}")
async def edit_draft(draft_id: int, body: DraftUpdate, session: Session) -> DraftOut:
    draft = await _draft(session, draft_id)
    if draft.status not in (DraftStatus.PENDING, DraftStatus.SEND_FAILED):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Draft is already {draft.status}")
    if body.subject is not None:
        draft.subject = body.subject
    if body.body is not None:
        draft.body = body.body
    await session.commit()
    return DraftOut.model_validate(draft)


@router.post("/drafts/{draft_id}/approve")
async def approve_draft(
    draft_id: int, session: Session, services: ServicesDep, reviewer: Reviewer
) -> DraftOut:
    """Send via n8n's "Send reply" workflow. On a send failure the draft stays retryable."""
    draft = await _draft(session, draft_id)
    try:
        await send_draft(session, services.n8n, draft, reviewer)
    except SendError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return DraftOut.model_validate(draft)


@router.post("/drafts/{draft_id}/reject")
async def reject_draft(draft_id: int, session: Session, reviewer: Reviewer) -> DraftOut:
    draft = await _draft(session, draft_id)
    if draft.status == DraftStatus.SENT:
        raise HTTPException(status.HTTP_409_CONFLICT, "Draft was already sent")
    draft.status = DraftStatus.REJECTED
    draft.reviewed_by = reviewer
    draft.reviewed_at = datetime.now(UTC)
    await session.commit()
    return DraftOut.model_validate(draft)


# ---------------------------------------------------------------- inquiries


@router.get("/inquiries")
async def list_inquiries(
    session: Session,
    view: Literal["action", "all"] = "all",
    status_: Annotated[InquiryStatus | None, Query(alias="status")] = None,
    type_: Annotated[Literal["employer", "candidate", "spam"] | None, Query(alias="type")] = None,
    q: str = "",
    limit: int = 100,
) -> list[InquiryOut]:
    """view=action: what needs a person (draft to approve, type to confirm, failed classification)."""
    query = (
        select(Inquiry)
        .outerjoin(Draft, Draft.inquiry_id == Inquiry.id)
        .options(selectinload(Inquiry.draft))
        .order_by(Inquiry.received_at.desc())
        .limit(min(limit, 500))
    )
    if view == "action":
        query = query.where(
            or_(
                Inquiry.status.in_([InquiryStatus.REVIEW, InquiryStatus.FAILED]),
                Draft.status.in_(DRAFT_OPEN),
            )
        )
    if status_ is not None:
        query = query.where(Inquiry.status == status_)
    if type_ is not None:
        query = query.where(Inquiry.inquiry_type == type_)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                Inquiry.contact_name.ilike(like),
                Inquiry.contact_email.ilike(like),
                Inquiry.contact_phone.ilike(like),
                Inquiry.contact_company.ilike(like),
                Inquiry.subject.ilike(like),
                Inquiry.body.ilike(like),
            )
        )
    return [InquiryOut.model_validate(i) for i in await session.scalars(query)]


@router.get("/inquiries/{inquiry_id}")
async def show_inquiry(inquiry_id: int, session: Session) -> InquiryOut:
    return InquiryOut.model_validate(await _inquiry(session, inquiry_id))


class ReviewDecision(BaseModel):
    type: Literal["employer", "candidate", "spam"]


@router.post("/inquiries/{inquiry_id}/resolve-review")
async def resolve(
    inquiry_id: int, decision: ReviewDecision, session: Session, services: ServicesDep
) -> InquiryOut:
    """Confirm the type of a low-confidence inquiry; it is then routed through n8n."""
    row = await _inquiry(session, inquiry_id)
    try:
        await resolve_review(session, services, row, decision.type)
    except ActionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return await _fresh(session, inquiry_id)


@router.post("/inquiries/{inquiry_id}/retry")
async def retry(inquiry_id: int, session: Session, services: ServicesDep) -> InquiryOut:
    """Re-classify an inquiry whose classification failed, then route it through n8n."""
    row = await _inquiry(session, inquiry_id)
    try:
        await retry_inquiry(session, services, row)
    except ActionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return await _fresh(session, inquiry_id)


# ---------------------------------------------------------------- failure log


@router.get("/failed-runs")
async def list_failed_runs(
    session: Session, unresolved_only: bool = True, limit: int = 100
) -> list[FailedRunOut]:
    query = select(FailedRun).order_by(FailedRun.created_at.desc()).limit(min(limit, 500))
    if unresolved_only:
        query = query.where(FailedRun.resolved.is_(False))
    return [FailedRunOut.model_validate(r) for r in await session.scalars(query)]


@router.post("/failed-runs/{run_id}/resolve")
async def resolve_failed_run(run_id: int, session: Session) -> FailedRunOut:
    if (run := await session.get(FailedRun, run_id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Failed run not found")
    run.resolved = True
    await session.commit()
    return FailedRunOut.model_validate(run)


# ---------------------------------------------------------------- overview


@router.get("/stats")
async def stats(session: Session) -> Stats:
    async def count(*where) -> int:
        return await session.scalar(select(func.count()).select_from(Inquiry).where(*where)) or 0

    since = datetime.now(UTC) - timedelta(hours=24)
    today = Inquiry.received_at >= since
    # Type counts only include confirmed types, not the AI's guess on an inquiry still in review.
    known = Inquiry.status.not_in([InquiryStatus.REVIEW, InquiryStatus.FAILED])
    return Stats(
        drafts_waiting=await session.scalar(
            select(func.count()).select_from(Draft).where(Draft.status.in_(DRAFT_OPEN))
        )
        or 0,
        to_review=await count(Inquiry.status == InquiryStatus.REVIEW),
        failed_inquiries=await count(Inquiry.status == InquiryStatus.FAILED),
        open_failures=await session.scalar(
            select(func.count()).select_from(FailedRun).where(FailedRun.resolved.is_(False))
        )
        or 0,
        today_total=await count(today),
        today_employer=await count(today, known, Inquiry.inquiry_type == "employer"),
        today_candidate=await count(today, known, Inquiry.inquiry_type == "candidate"),
        today_spam=await count(today, known, Inquiry.inquiry_type == "spam"),
        today_urgent=await count(today, known, Inquiry.inquiry_type == "employer", Inquiry.urgency == "high"),
    )


@router.get("/meta")
async def meta(services: ServicesDep) -> Meta:
    s = services.settings
    return Meta(hubspot_portal_id=s.hubspot_portal_id, n8n_base_url=s.n8n_base_url.rstrip("/"))
