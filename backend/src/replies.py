"""Send an approved draft through n8n."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from .models import Draft, DraftStatus, Inquiry, Source
from .n8n import N8nClient


class SendError(Exception):
    pass


async def send_draft(session: AsyncSession, n8n: N8nClient, draft: Draft, reviewer: str) -> Draft:
    if draft.status not in (DraftStatus.PENDING, DraftStatus.SEND_FAILED):
        raise SendError(f"Draft is already {draft.status}")
    if draft.channel not in ("email", "whatsapp") or not draft.to_address:
        raise SendError(
            "This draft has no automatic channel; contact the sender manually and reject the draft"
        )

    inquiry = await session.get(Inquiry, draft.inquiry_id)
    reply_to = None
    if draft.channel == "email" and inquiry is not None and inquiry.source == Source.EMAIL:
        reply_to = inquiry.thread_ref  # Gmail message id: reply in the same thread

    draft.reviewed_by = reviewer
    draft.reviewed_at = datetime.now(UTC)
    try:
        await n8n.send_reply(
            channel=draft.channel,
            to=draft.to_address,
            subject=draft.subject,
            body=draft.body,
            draft_id=draft.id,
            inquiry_id=draft.inquiry_id,
            reply_to_message_id=reply_to,
        )
    except Exception as exc:
        draft.status = DraftStatus.SEND_FAILED
        draft.error = f"{type(exc).__name__}: {exc}"[:4000]
        await session.commit()
        raise SendError(draft.error) from exc

    draft.status = DraftStatus.SENT
    draft.sent_at = datetime.now(UTC)
    draft.error = None
    await session.commit()
    return draft
