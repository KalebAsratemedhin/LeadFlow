"""Gmail message -> normalized inquiry.

Input is one item from n8n's Gmail Trigger with "Simplify" OFF: n8n fetches the message in
raw format and parses it with mailparser, giving
    {id, threadId, labelIds, from: {value: [{address, name}], text}, subject, text, html,
     messageId, headers: {"auto-submitted": "Auto-Submitted: auto-replied", ...}, ...}
(`html` is false when the message has no HTML part.)
"""

import html
import re
from typing import Any

from ..models import Source
from ..schemas import Contact, NormalizedInquiry


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", "", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", markup)
    return html.unescape(re.sub(r"<[^>]+>", "", markup)).strip()


def _strip_quoted(text: str) -> str:
    """Drop the quoted thread below a reply so the model sees only the new message."""
    lines = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^On .+ wrote:$", line.strip()):
            break
        lines.append(line)
    return "\n".join(lines).strip() or text.strip()


def _header(item: dict[str, Any], name: str) -> str:
    """mailparser keeps each header as its full raw line ("Name: value"), keyed by lowercase name."""
    line = (item.get("headers") or {}).get(name.lower()) or ""
    return line.split(":", 1)[1].strip() if ":" in line else line.strip()


def is_automated(item: dict[str, Any]) -> bool:
    """Out-of-office replies, newsletters and mailing lists are not inquiries."""
    if _header(item, "Auto-Submitted").lower() not in ("", "no"):
        return True
    if _header(item, "Precedence").lower() in ("bulk", "list", "junk", "auto_reply"):
        return True
    return bool(_header(item, "List-Unsubscribe") or _header(item, "List-Id"))


def parse_gmail(item: dict[str, Any], own_address: str = "") -> NormalizedInquiry | None:
    """Returns None for mail that should be ignored (automated, or sent by the inbox itself)."""
    if not item.get("id"):
        raise ValueError("Gmail item has no message id; is the trigger's 'Simplify' option off?")
    if is_automated(item):
        return None
    sender = ((item.get("from") or {}).get("value") or [{}])[0]
    address = (sender.get("address") or "").lower()
    if own_address and address == own_address.lower():
        return None

    text = item.get("text") or ""
    if not text.strip() and isinstance(item.get("html"), str):
        text = _html_to_text(item["html"])

    return NormalizedInquiry(
        source=Source.EMAIL,
        external_id=item["id"],  # Gmail message id: unique per mailbox, and what "reply" needs
        contact=Contact(name=sender.get("name") or None, email=address or None),
        subject=item.get("subject") or None,
        body=_strip_quoted(text),
        thread_ref=item["id"],
        raw={
            "gmail_id": item["id"],
            "thread_id": item.get("threadId"),
            "message_id": item.get("messageId"),
            "from": (item.get("from") or {}).get("text"),
            "date": item.get("date"),
        },
    )
