from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Source(StrEnum):
    WEBFORM = "webform"
    EMAIL = "email"
    WHATSAPP = "whatsapp"


class InquiryStatus(StrEnum):
    RECEIVED = "received"  # stored, not yet classified (or classification failed)
    CLASSIFIED = "classified"  # handed to n8n for HubSpot/Slack
    REVIEW = "review"  # low confidence: waiting for a person on /review
    ROUTED = "routed"  # n8n reported HubSpot sync done (or spam: nothing to do)
    FAILED = "failed"  # classification failed; n8n retries / failure log


class DraftStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    REJECTED = "rejected"
    SEND_FAILED = "send_failed"


class Inquiry(Base):
    """One inbound message. (source, external_id) is unique, which is what makes intake idempotent."""

    __tablename__ = "inquiries"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_inquiries_source_external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default=InquiryStatus.RECEIVED, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)

    contact_name: Mapped[str | None] = mapped_column(String(255))
    contact_email: Mapped[str | None] = mapped_column(String(320), index=True)
    contact_phone: Mapped[str | None] = mapped_column(String(50), index=True)
    contact_company: Mapped[str | None] = mapped_column(String(255))
    subject: Mapped[str | None] = mapped_column(String(998))
    body: Mapped[str] = mapped_column(Text, default="")
    # Email Message-ID or WhatsApp sender id: where a reply goes.
    thread_ref: Mapped[str | None] = mapped_column(String(998))
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONType)

    classification: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    inquiry_type: Mapped[str | None] = mapped_column(String(20), index=True)
    urgency: Mapped[str | None] = mapped_column(String(10))
    confidence: Mapped[float | None] = mapped_column(Float)
    needs_review: Mapped[bool | None] = mapped_column(Boolean)

    hubspot_contact_id: Mapped[str | None] = mapped_column(String(40))
    hubspot_company_id: Mapped[str | None] = mapped_column(String(40))
    hubspot_deal_id: Mapped[str | None] = mapped_column(String(40))
    n8n_execution_id: Mapped[str | None] = mapped_column(String(64))
    routed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    draft: Mapped["Draft | None"] = relationship(back_populates="inquiry", uselist=False)


class Draft(Base):
    """A suggested first reply. Nothing is sent until a person approves it."""

    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inquiry_id: Mapped[int] = mapped_column(ForeignKey("inquiries.id", ondelete="CASCADE"), unique=True)
    channel: Mapped[str] = mapped_column(String(20))  # email | whatsapp | manual
    to_address: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(String(998))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=DraftStatus.PENDING, index=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(255))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    inquiry: Mapped[Inquiry] = relationship(back_populates="draft")


class FailedRun(Base):
    """The failure log: n8n's error workflow posts here, and the service logs its own failures."""

    __tablename__ = "failed_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    origin: Mapped[str] = mapped_column(String(20))  # n8n | service
    inquiry_id: Mapped[int | None] = mapped_column(
        ForeignKey("inquiries.id", ondelete="SET NULL"), index=True
    )
    workflow_name: Mapped[str | None] = mapped_column(String(255))
    execution_id: Mapped[str | None] = mapped_column(String(64))
    execution_url: Mapped[str | None] = mapped_column(String(1000))
    step: Mapped[str | None] = mapped_column(String(255))  # n8n node name or service step
    error_message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AdminUser(Base):
    """A person who can sign in to the admin dashboard (reviewers, sales, ops)."""

    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)  # stored lower-case
    name: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminSession(Base):
    """A signed-in browser. Only a SHA-256 of the cookie token is stored."""

    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    user: Mapped[AdminUser] = relationship(lazy="joined")
