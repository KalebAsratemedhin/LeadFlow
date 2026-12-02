"""The routing plan: everything n8n needs to update HubSpot and Slack for one inquiry.

The service decides *what* to write; n8n does the writing with its own credentials. Keeping
the payloads here (not in n8n expressions) means the logic is unit-tested and n8n nodes stay
simple: they pass these objects straight into HTTP requests.
"""

from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .models import Inquiry, InquiryStatus

FREE_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "hotmail.com", "hotmail.co.uk",
        "outlook.com", "live.com", "msn.com", "icloud.com", "me.com", "aol.com", "proton.me",
        "protonmail.com", "gmx.com", "mail.com", "yandex.com",
    }
)  # fmt: skip

# HubSpot-defined association type IDs (https://developers.hubspot.com/docs/api/crm/associations)
ASSOC = {
    "contact_to_company": 279,
    "company_to_contact": 280,
    "deal_to_contact": 3,
    "deal_to_company": 341,
    "note_to_contact": 202,
    "note_to_company": 190,
    "note_to_deal": 214,
}

CONTACT_ID = "__CONTACT_ID__"  # n8n substitutes the contact id found or created earlier in the run


def route_for(row: Inquiry) -> str:
    """employer | candidate | spam | review | skip  (n8n only acts on employer/candidate)"""
    if row.inquiry_type == "spam":
        return "spam"
    if row.routed_at is not None:
        return "skip"
    if row.status == InquiryStatus.REVIEW:
        return "review"
    return row.inquiry_type or "review"


def split_name(name: str | None) -> tuple[str | None, str | None]:
    if not name:
        return None, None
    parts = name.strip().split(maxsplit=1)
    return parts[0], parts[1] if len(parts) > 1 else None


def company_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1].lower()
    return None if domain in FREE_EMAIL_DOMAINS else domain


def _eq(prop: str, value: str) -> dict[str, str]:
    return {"propertyName": prop, "operator": "EQ", "value": value}


def _search(groups: list[list[dict[str, str]]], props: list[str]) -> dict[str, Any]:
    return {
        "filterGroups": [{"filters": g} for g in groups],  # groups are ORed
        "properties": props,
        "sorts": [{"propertyName": "createdate", "direction": "ASCENDING"}],
        "limit": 1,
    }


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")


def hubspot_payloads(row: Inquiry, s: Settings) -> dict[str, Any] | None:
    if row.inquiry_type not in ("employer", "candidate"):
        return None
    c = row.classification or {}
    first, last = split_name(row.contact_name)

    contact_props = {
        "email": row.contact_email,
        "phone": row.contact_phone,
        "firstname": first,
        "lastname": last,
        "company": row.contact_company,
    }
    if s.hubspot_contact_type_property:
        contact_props[s.hubspot_contact_type_property] = row.inquiry_type
    contact_props = {k: v for k, v in contact_props.items() if v}

    groups = []
    if row.contact_email:
        groups.append([_eq("email", row.contact_email)])
    if row.contact_phone:
        groups += [[_eq("phone", row.contact_phone)], [_eq("mobilephone", row.contact_phone)]]

    company = deal = None
    if row.inquiry_type == "employer":
        domain = company_domain(row.contact_email)
        name = row.contact_company
        if domain or name:
            cgroups = []
            if domain:
                cgroups.append([_eq("domain", domain)])
            if name:
                cgroups.append([_eq("name", name)])
            company = {
                "search": _search(cgroups, ["name", "domain"]),
                "properties": {k: v for k, v in {"name": name or domain, "domain": domain}.items() if v},
                "association_type_id": ASSOC["company_to_contact"],  # when creating the company
                "link_association_type_id": ASSOC["contact_to_company"],  # when it already exists
            }
        who = name or row.contact_name or row.contact_email or row.contact_phone or "Unknown"
        role = c.get("role")
        deal = {
            "search": _search(
                [
                    [
                        _eq("associations.contact", CONTACT_ID),
                        _eq("pipeline", s.hubspot_pipeline_id),
                        _eq("hs_is_closed", "false"),
                    ]
                ],
                ["dealname", "dealstage"],
            ),
            "properties": {
                "dealname": (f"{who} - {role}" if role else f"{who} - new hiring inquiry")[:250],
                "pipeline": s.hubspot_pipeline_id,
                "dealstage": s.hubspot_deal_stage_id,
            },
            "association_type_ids": {
                "contact": ASSOC["deal_to_contact"],
                "company": ASSOC["deal_to_company"],
            },
        }

    note_body = (
        f"<p><b>New {row.inquiry_type} inquiry via {row.source}</b> (urgency: {row.urgency})</p>"
        f"<p>{_html(c.get('summary') or '')}</p>"
        f"<p><i>Original message:</i><br>{_html(row.body)}</p>"
    )
    return {
        "base_url": s.hubspot_api_base.rstrip("/"),
        "contact": {
            "search": _search(
                groups, list({"email", "phone", "firstname", "lastname", "company"} | set(contact_props))
            ),
            "properties": contact_props,
        },
        "company": company,
        "deal": deal,
        "note": {
            "properties": {"hs_note_body": note_body, "hs_timestamp": datetime.now(UTC).isoformat()},
            "association_type_ids": {
                "contact": ASSOC["note_to_contact"],
                "company": ASSOC["note_to_company"],
                "deal": ASSOC["note_to_deal"],
            },
        },
    }


def slack_alert(row: Inquiry, s: Settings) -> dict[str, str] | None:
    if row.inquiry_type != "employer" or row.urgency != "high":
        return None
    c = row.classification or {}
    who = " at ".join(x for x in (row.contact_name, row.contact_company) if x) or "Unknown sender"
    role = f" ({c['role']})" if c.get("role") else ""
    contact = row.contact_email or row.contact_phone or "n/a"
    lines = [
        f":rotating_light: *High-priority employer lead: {who}{role}*",
        c.get("summary") or "",
        f"*Why urgent:* {c.get('urgency_reason') or '-'}",
        f"*Contact:* {contact} · *via* {row.source}",
        f"<{s.dashboard_url.rstrip('/')}/?inquiry={row.id}|Review the draft reply>",
    ]
    return {"text": "\n".join(x for x in lines if x)}


def build_plan(row: Inquiry, s: Settings, *, duplicate: bool) -> dict[str, Any]:
    route = route_for(row)
    c = row.classification or {}
    active = route in ("employer", "candidate")
    base = (s.callback_base_url or s.public_base_url).rstrip("/")
    return {
        "inquiry_id": row.id,
        "duplicate": duplicate,
        "route": route,
        "source": row.source,
        "type": row.inquiry_type,
        "urgency": row.urgency,
        "confidence": row.confidence,
        "lead": {
            "name": row.contact_name,
            "email": row.contact_email,
            "phone": row.contact_phone,
            "company": row.contact_company,
            "role": c.get("role"),
        },
        "summary": c.get("summary"),
        "draft_id": row.draft.id if row.draft else None,
        "alert": active and slack_alert(row, s) is not None,
        "hubspot": hubspot_payloads(row, s) if active else None,
        "slack": slack_alert(row, s) if active else None,
        "callback_url": f"{base}/v1/inquiries/{row.id}/routed",
    }
