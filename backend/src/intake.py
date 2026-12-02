"""Store an inquiry once, classify it, create its draft reply, and return n8n's routing plan."""

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .classifier import Classifier
from .config import Settings
from .models import Draft, FailedRun, Inquiry, InquiryStatus, Source
from .routing import build_plan
from .schemas import Contact, NormalizedInquiry

if TYPE_CHECKING:
    from .services import Services

log = logging.getLogger(__name__)


class IntakeFailed(Exception):
    def __init__(self, inquiry_id: int, message: str) -> None:
        super().__init__(message)
        self.inquiry_id = inquiry_id


async def _get(session: AsyncSession, inq: NormalizedInquiry) -> Inquiry | None:
    return await session.scalar(
        select(Inquiry)
        .options(selectinload(Inquiry.draft))
        .where(Inquiry.source == inq.source.value, Inquiry.external_id == inq.external_id)
    )


async def store(session: AsyncSession, inq: NormalizedInquiry) -> tuple[Inquiry, bool]:
    """Insert the inquiry, or return the existing row. Returns (row, existed)."""
    if (row := await _get(session, inq)) is not None:
        return row, True
    row = Inquiry(
        source=inq.source.value,
        external_id=inq.external_id,
        contact_name=inq.contact.name,
        contact_email=inq.contact.email.lower() if inq.contact.email else None,
        contact_phone=inq.contact.phone,
        contact_company=inq.contact.company,
        subject=inq.subject,
        body=inq.body,
        thread_ref=inq.thread_ref,
        raw=inq.raw,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()  # lost a race with a concurrent delivery of the same message
        row = await _get(session, inq)
        assert row is not None
        return row, True
    await session.refresh(row, ["draft"])
    return row, False


def to_normalized(row: Inquiry) -> NormalizedInquiry:
    return NormalizedInquiry(
        source=Source(row.source),
        external_id=row.external_id,
        contact=Contact(
            name=row.contact_name,
            email=row.contact_email,
            phone=row.contact_phone,
            company=row.contact_company,
        ),
        subject=row.subject,
        body=row.body,
        thread_ref=row.thread_ref,
    )


def reply_target(row: Inquiry) -> tuple[str, str | None]:
    """Where an approved reply goes: (channel, address)."""
    if row.source == Source.WHATSAPP and row.thread_ref:
        return "whatsapp", row.thread_ref
    if row.contact_email:
        return "email", row.contact_email
    return "manual", row.contact_phone


async def ensure_draft(session: AsyncSession, row: Inquiry) -> None:
    text = (row.classification or {}).get("draft_reply")
    if not text or row.inquiry_type == "spam" or row.draft is not None:
        return
    channel, to = reply_target(row)
    subject = None
    if channel == "email":
        # Gmail replies keep the original subject; this is used for new emails (e.g. web form inquiries).
        base = row.subject or "Your enquiry"
        subject = base if base.lower().startswith("re:") else f"Re: {base}"
    row.draft = Draft(inquiry_id=row.id, channel=channel, to_address=to, subject=subject, body=text)
    await session.commit()


async def classify(session: AsyncSession, classifier: Classifier, settings: Settings, row: Inquiry) -> None:
    try:
        result = await classifier.classify(to_normalized(row))
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        log.warning("Classification failed for inquiry %s: %s", row.id, message)
        row.status = InquiryStatus.FAILED
        row.last_error = message[:4000]
        session.add(
            FailedRun(origin="service", inquiry_id=row.id, step="classify", error_message=message[:4000])
        )
        await session.commit()
        raise IntakeFailed(row.id, message) from exc

    c = result.classification
    row.classification = {**c.model_dump(), "_meta": {"model": result.model, "usage": result.usage}}
    row.inquiry_type = c.type
    row.urgency = "low" if c.type == "spam" else c.urgency
    row.confidence = c.confidence
    row.needs_review = c.type != "spam" and c.confidence < settings.review_confidence_threshold
    row.last_error = None
    # Fill gaps the channel didn't provide; what the sender typed always wins.
    row.contact_name = row.contact_name or c.name
    row.contact_email = row.contact_email or (c.email.lower() if c.email else None)
    row.contact_phone = row.contact_phone or c.phone
    row.contact_company = row.contact_company or c.company
    if c.type == "spam":
        row.status = InquiryStatus.ROUTED
        row.routed_at = datetime.now(UTC)  # nothing for n8n to do
    elif row.needs_review:
        row.status = InquiryStatus.REVIEW
    else:
        row.status = InquiryStatus.CLASSIFIED
    await session.commit()


async def intake(
    session: AsyncSession, classifier: Classifier, settings: Settings, inq: NormalizedInquiry
) -> dict[str, Any]:
    """Idempotent: a redelivered message is classified at most once and routed at most once."""
    row, existed = await store(session, inq)
    if row.classification is None:
        await classify(session, classifier, settings, row)
    if row.routed_at is None and not row.needs_review:
        await ensure_draft(session, row)
    return build_plan(row, settings, duplicate=existed)


# ---------------------------------------------------------------- actions from the review page


async def get_inquiry(session: AsyncSession, inquiry_id: int) -> Inquiry | None:
    return await session.scalar(
        select(Inquiry).options(selectinload(Inquiry.draft)).where(Inquiry.id == inquiry_id)
    )


class ActionError(Exception):
    pass


async def resolve_review(session: AsyncSession, services: "Services", row: Inquiry, kind: str) -> None:
    """A person confirmed the type of a low-confidence inquiry: route it through n8n."""
    if row.status != InquiryStatus.REVIEW:
        raise ActionError(f"Inquiry {row.id} is not waiting for review")
    row.inquiry_type = kind
    row.needs_review = False
    if kind == "spam":
        row.urgency = "low"
        row.status = InquiryStatus.ROUTED
        row.routed_at = datetime.now(UTC)
        await session.commit()
        return
    row.status = InquiryStatus.CLASSIFIED
    await session.commit()
    await ensure_draft(session, row)
    try:
        await services.n8n.route(build_plan(row, services.settings, duplicate=False))
    except Exception as exc:
        row.needs_review = True
        row.status = InquiryStatus.REVIEW
        await session.commit()
        raise ActionError(f"Could not hand inquiry {row.id} to n8n: {exc}") from exc


async def retry_inquiry(session: AsyncSession, services: "Services", row: Inquiry) -> None:
    """Re-run a message whose classification failed, then hand it to n8n."""
    if row.status != InquiryStatus.FAILED:
        raise ActionError(f"Inquiry {row.id} is {row.status}, not failed")
    try:
        await classify(session, services.classifier, services.settings, row)
    except IntakeFailed as exc:
        raise ActionError(f"Classification failed again: {exc}") from exc
    if row.routed_at is not None or row.needs_review:
        return
    await ensure_draft(session, row)
    try:
        await services.n8n.route(build_plan(row, services.settings, duplicate=False))
    except Exception as exc:
        raise ActionError(f"Classified, but could not hand inquiry {row.id} to n8n: {exc}") from exc
