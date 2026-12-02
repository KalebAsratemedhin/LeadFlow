"""Server-rendered review page: approve/edit/reject drafts, resolve unsure inquiries, handle failures."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..intake import ActionError, get_inquiry, resolve_review, retry_inquiry
from ..models import Draft, DraftStatus, FailedRun, Inquiry, InquiryStatus
from ..replies import SendError, send_draft
from ..security import Reviewer, require_reviewer
from .deps import ServicesDep, Session

templates = Jinja2Templates(directory=Path(__file__).parent.parent / "templates")


def same_origin(request: Request) -> None:
    """Browsers send Basic credentials automatically, so block cross-site form posts."""
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin or urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-origin request blocked")


router = APIRouter(prefix="/review", tags=["review page"], dependencies=[Depends(require_reviewer)])
post_guard = [Depends(same_origin)]


def back(message: str = "") -> RedirectResponse:
    url = "/review" + (f"?msg={quote(message)}" if message else "")
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("", response_class=HTMLResponse)
async def review_page(
    request: Request, session: Session, services: ServicesDep, reviewer: Reviewer, msg: str = ""
) -> HTMLResponse:
    drafts = await session.scalars(
        select(Draft)
        .options(selectinload(Draft.inquiry))
        .where(Draft.status.in_([DraftStatus.PENDING, DraftStatus.SEND_FAILED]))
        .order_by(Draft.created_at)
    )
    to_review = await session.scalars(
        select(Inquiry).where(Inquiry.status == InquiryStatus.REVIEW).order_by(Inquiry.received_at)
    )
    failed_inquiries = await session.scalars(
        select(Inquiry).where(Inquiry.status == InquiryStatus.FAILED).order_by(Inquiry.received_at)
    )
    failed_runs = await session.scalars(
        select(FailedRun).where(FailedRun.resolved.is_(False)).order_by(FailedRun.created_at.desc()).limit(50)
    )
    return templates.TemplateResponse(
        request,
        "review.html",
        {
            "reviewer": reviewer,
            "drafts": list(drafts),
            "to_review": list(to_review),
            "failed_inquiries": list(failed_inquiries),
            "failed_runs": list(failed_runs),
            "n8n_base_url": services.settings.n8n_base_url.rstrip("/"),
            "msg": msg,
        },
    )


@router.post("/drafts/{draft_id}", dependencies=post_guard)
async def act_on_draft(
    draft_id: int,
    session: Session,
    services: ServicesDep,
    reviewer: Reviewer,
    action: Annotated[str, Form()],
    body: Annotated[str, Form()] = "",
    subject: Annotated[str, Form()] = "",
) -> RedirectResponse:
    draft = await session.get(Draft, draft_id)
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if draft.status not in (DraftStatus.PENDING, DraftStatus.SEND_FAILED):
        return back(f"Draft {draft_id} is already {draft.status}")
    if body.strip():
        draft.body = body.strip()
    if subject.strip():
        draft.subject = subject.strip()

    if action == "reject":
        draft.status = DraftStatus.REJECTED
        draft.reviewed_by = reviewer
        draft.reviewed_at = datetime.now(UTC)
        await session.commit()
        return back(f"Draft {draft_id} rejected")
    if action == "save":
        await session.commit()
        return back(f"Draft {draft_id} saved")
    if action == "send":
        try:
            await send_draft(session, services.n8n, draft, reviewer)
        except SendError as exc:
            return back(f"Draft {draft_id} not sent: {exc}")
        return back(f"Draft {draft_id} sent")
    raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown action")


@router.post("/inquiries/{inquiry_id}/type", dependencies=post_guard)
async def set_type(
    inquiry_id: int, session: Session, services: ServicesDep, type: Annotated[str, Form()]
) -> RedirectResponse:
    if type not in ("employer", "candidate", "spam"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid type")
    row = await get_inquiry(session, inquiry_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        await resolve_review(session, services, row, type)
    except ActionError as exc:
        return back(str(exc))
    return back(f"Inquiry {inquiry_id} marked as {type}")


@router.post("/inquiries/{inquiry_id}/retry", dependencies=post_guard)
async def retry(inquiry_id: int, session: Session, services: ServicesDep) -> RedirectResponse:
    row = await get_inquiry(session, inquiry_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        await retry_inquiry(session, services, row)
    except ActionError as exc:
        return back(str(exc))
    return back(f"Inquiry {inquiry_id} processed")


@router.post("/failed-runs/{run_id}/resolve", dependencies=post_guard)
async def resolve_run(run_id: int, session: Session) -> RedirectResponse:
    run = await session.get(FailedRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    run.resolved = True
    await session.commit()
    return back(f"Failure {run_id} marked resolved")
