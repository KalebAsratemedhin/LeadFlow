from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import Source


class Contact(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None


class NormalizedInquiry(BaseModel):
    """What every channel adapter produces. Nothing downstream knows which channel a message came from."""

    source: Source
    external_id: str
    contact: Contact = Field(default_factory=Contact)
    subject: str | None = None
    body: str = ""
    thread_ref: str | None = None
    raw: dict[str, Any] | None = None


class Classification(BaseModel):
    """Structured output requested from the model. Field descriptions are sent as part of the JSON schema."""

    type: Literal["employer", "candidate", "spam"]
    confidence: float = Field(description="0 to 1: how sure you are of `type`")
    reasoning: str = Field(description="One sentence: why this type")
    name: str | None
    company: str | None
    role: str | None = Field(description="Job title being hired for (employer) or sought (candidate)")
    urgency: Literal["high", "medium", "low"]
    urgency_reason: str
    email: str | None
    phone: str | None
    location: str | None
    summary: str = Field(description="One or two sentences for the CRM note")
    draft_reply: str | None = Field(description="First reply for a human to approve; null for spam")


# ---- API responses


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    inquiry_id: int
    channel: str
    to_address: str | None
    subject: str | None
    body: str
    status: str
    reviewed_by: str | None
    reviewed_at: datetime | None
    sent_at: datetime | None
    error: str | None
    created_at: datetime


class DraftUpdate(BaseModel):
    subject: str | None = None
    body: str | None = None


class DraftDecision(BaseModel):
    reviewer: str = Field(min_length=1, max_length=255)


class InquiryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    status: str
    last_error: str | None
    contact_name: str | None
    contact_email: str | None
    contact_phone: str | None
    contact_company: str | None
    subject: str | None
    body: str
    inquiry_type: str | None
    urgency: str | None
    confidence: float | None
    needs_review: bool | None
    classification: dict[str, Any] | None
    hubspot_contact_id: str | None
    hubspot_company_id: str | None
    hubspot_deal_id: str | None
    n8n_execution_id: str | None
    routed_at: datetime | None
    received_at: datetime
    draft: DraftOut | None = None


class FailedRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    origin: str
    inquiry_id: int | None
    workflow_name: str | None
    execution_id: str | None
    execution_url: str | None
    step: str | None
    error_message: str
    resolved: bool
    created_at: datetime


# ---- admin dashboard


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1000)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str


class Stats(BaseModel):
    drafts_waiting: int
    to_review: int
    failed_inquiries: int
    open_failures: int
    today_total: int
    today_employer: int
    today_candidate: int
    today_spam: int
    today_urgent: int


class Meta(BaseModel):
    """Values the dashboard needs to build links."""

    hubspot_portal_id: str
    n8n_base_url: str
