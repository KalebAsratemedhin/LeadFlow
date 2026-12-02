"""Website form submission -> normalized inquiry.

Accepts the field names common form builders use (WordPress/Contact Form 7, Webflow,
Typeform-style), so the client's existing form only needs its action URL changed.
"""

import hashlib
from typing import Any

from ..models import Source
from ..schemas import Contact, NormalizedInquiry

FIELDS = {
    "name": ("name", "full_name", "fullName", "your-name"),
    "email": ("email", "email_address", "your-email"),
    "phone": ("phone", "telephone", "mobile", "your-phone"),
    "company": ("company", "company_name", "organisation", "organization"),
    "subject": ("subject", "topic", "enquiry_type", "inquiry_type"),
    "message": ("message", "body", "comments", "your-message", "enquiry", "inquiry"),
    "id": ("submission_id", "submissionId", "entry_id", "id"),
}


class EmptySubmission(ValueError):
    pass


def _pick(data: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def normalize_webform(data: dict[str, Any]) -> NormalizedInquiry:
    v = {field: _pick(data, keys) for field, keys in FIELDS.items()}
    if not (v["message"] or v["email"] or v["phone"]):
        raise EmptySubmission("Submission has no message, email or phone")

    external_id = v["id"]
    if not external_id:
        # No form-side ID: hash the content so a double-clicked submit is processed once.
        key = "|".join((v["email"] or "", v["phone"] or "", v["message"] or "")).lower()
        external_id = "sha1-" + hashlib.sha1(key.encode()).hexdigest()

    return NormalizedInquiry(
        source=Source.WEBFORM,
        external_id=external_id,
        contact=Contact(name=v["name"], email=v["email"], phone=v["phone"], company=v["company"]),
        subject=v["subject"],
        body=v["message"] or "",
        raw={k: val for k, val in data.items() if isinstance(val, str | int | float | bool | None)},
    )
