"""WhatsApp Business messages -> normalized inquiries.

n8n's WhatsApp Trigger verifies Meta's signature and emits one item per `change.value`
({messaging_product, metadata, contacts, messages | statuses, field}). The full webhook
body ({object, entry: [...]}) is accepted too.
"""

from typing import Any

from ..models import Source
from ..schemas import Contact, NormalizedInquiry


def _values(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if "entry" in payload:
        return [
            change.get("value") or {}
            for entry in payload.get("entry") or []
            for change in entry.get("changes") or []
        ]
    return [payload]


def parse_whatsapp(payload: dict[str, Any]) -> list[NormalizedInquiry]:
    """Extract inbound user messages. Status updates (sent/delivered/read) are ignored."""
    inquiries: list[NormalizedInquiry] = []
    for value in _values(payload):
        names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
        for msg in value.get("messages") or []:
            sender = msg.get("from")
            if not sender or not msg.get("id"):
                continue
            inquiries.append(
                NormalizedInquiry(
                    source=Source.WHATSAPP,
                    external_id=msg["id"],
                    contact=Contact(name=names.get(sender), phone=f"+{sender.lstrip('+')}"),
                    body=_message_text(msg),
                    thread_ref=sender,
                    raw=msg,
                )
            )
    return inquiries


def _message_text(msg: dict[str, Any]) -> str:
    kind = msg.get("type")
    if kind == "text":
        return (msg.get("text") or {}).get("body", "")
    if kind in ("image", "document", "video"):
        caption = (msg.get(kind) or {}).get("caption") or ""
        return f"[{kind} attached] {caption}".strip()
    if kind == "button":
        return (msg.get("button") or {}).get("text", "")
    if kind == "interactive":
        inter = msg.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return reply.get("title", "")
    return f"[{kind} message]"
