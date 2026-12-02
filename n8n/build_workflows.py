#!/usr/bin/env python3
"""Generate the importable n8n workflows (n8n/workflows/*.json).

    python n8n/build_workflows.py                       # local docker-compose defaults
    python n8n/build_workflows.py --service-url https://intake.agency.example \\
        --gmail-sender-name "Recruitment Team" \\
        --whatsapp-phone-number-id 123456789012345 --sales-channel "#sales" --ops-channel "#ops"

Stdlib only. Workflows reference credentials by the fixed IDs below. When importing into
an instance that doesn't have them, open each red node and pick the credential.
"""

import argparse
import hashlib
import json
from pathlib import Path

WF = {
    "webform": "intakeWebform001",
    "gmail": "intakeGmail00001",
    "whatsapp": "intakeWhatsApp01",
    "route": "routeInquiry0001",
    "send": "sendReply0000001",
    "error": "errorHandler0001",
}
CRED = {
    "service": {"httpHeaderAuth": {"id": "svcApiKeyCred001", "name": "Intake service (X-API-Key)"}},
    "callback": {"httpHeaderAuth": {"id": "callbackHdrAuth1", "name": "Intake callback (X-Intake-Secret)"}},
    "hubspot": {"hubspotAppToken": {"id": "hubspotTokenCrd1", "name": "HubSpot service key"}},
    "slack": {"slackApi": {"id": "slackBotCred0001", "name": "Slack bot"}},
    "gmail": {"gmailOAuth2": {"id": "gmailOAuthCred01", "name": "Gmail (shared inbox)"}},
    "whatsapp": {"whatsAppApi": {"id": "waApiCred0000001", "name": "WhatsApp Business"}},
    "whatsapp_trigger": {
        "whatsAppTriggerApi": {"id": "waTriggerCred001", "name": "WhatsApp trigger (Meta app)"}
    },
}
P = "$('Plan').first().json"  # the routing plan inside "Route inquiry"


def uid(*parts: str) -> str:
    h = hashlib.sha1(":".join(parts).encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


class Workflow:
    def __init__(self, key: str, name: str, error_workflow: bool = True) -> None:
        self.id, self.name = WF[key], name
        self.nodes: list[dict] = []
        self.connections: dict[str, dict] = {}
        self.error_workflow = error_workflow

    def add(self, name: str, type_: str, version: float, pos: tuple[int, int], params: dict, **extra) -> str:
        self.nodes.append(
            {
                "id": uid(self.id, name),
                "name": name,
                "type": f"n8n-nodes-base.{type_}",
                "typeVersion": version,
                "position": list(pos),
                "parameters": params,
                **extra,
            }
        )
        return name

    def link(self, src: str, dst: str, output: int = 0) -> None:
        outs = self.connections.setdefault(src, {"main": []})["main"]
        while len(outs) <= output:
            outs.append([])
        outs[output].append({"node": dst, "type": "main", "index": 0})

    def chain(self, *names: str) -> None:
        for a, b in zip(names, names[1:], strict=False):
            self.link(a, b)

    def json(self) -> dict:
        settings = {
            "executionOrder": "v1",
            "saveDataErrorExecution": "all",
            "saveDataSuccessExecution": "all",
        }
        if self.error_workflow:
            settings["errorWorkflow"] = WF["error"]
        return {
            "id": self.id,
            "name": self.name,
            "active": False,
            "nodes": self.nodes,
            "connections": self.connections,
            "settings": settings,
            "pinData": {},
            "tags": [],
        }


# ------------------------------------------------------------------ node helpers


def http(
    method: str,
    url: str,
    *,
    cred: str,
    body: str | None = None,
    retries: bool = True,
) -> tuple[dict, dict]:
    """HTTP Request v4.2 params + node extras. `body` is an n8n expression producing a JSON string."""
    params: dict = {"method": method, "url": url}
    if cred == "hubspot":
        params |= {"authentication": "predefinedCredentialType", "nodeCredentialType": "hubspotAppToken"}
    else:
        params |= {"authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth"}
    if body is not None:
        params |= {"sendBody": True, "contentType": "json", "specifyBody": "json", "jsonBody": body}
    params["options"] = {"timeout": 60000}
    extra = {"credentials": CRED[cred]}
    if retries:
        extra |= {"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 5000}
    return params, extra


def condition(wf_id: str, name: str, expr: str) -> dict:
    """IF v2 / Filter v2 parameters for a single boolean expression."""
    return {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
            "conditions": [
                {
                    "id": uid(wf_id, name, "cond"),
                    "leftValue": "={{ " + expr + " }}",
                    "rightValue": "",
                    "operator": {"type": "boolean", "operation": "true", "singleValue": True},
                }
            ],
            "combinator": "and",
        },
        "options": {},
    }


def code(js: str) -> dict:
    return {"mode": "runOnceForAllItems", "jsCode": js.strip() + "\n"}


def slack_post(channel: str, text: str) -> tuple[dict, dict]:
    return (
        {
            "authentication": "accessToken",
            "resource": "message",
            "operation": "post",
            "select": "channel",
            "channelId": {"__rl": True, "value": channel, "mode": "name"},
            "messageType": "text",
            "text": text,
            "otherOptions": {"includeLinkToWorkflow": False, "mrkdwn": True},
        },
        {"credentials": CRED["slack"]},
    )


# ------------------------------------------------------------------ intake workflows


def intake(
    key: str, name: str, trigger: tuple[str, str, float, dict, dict], path: str, body: str, svc: str
) -> Workflow:
    wf = Workflow(key, name)
    t_name, t_type, t_ver, t_params, t_extra = trigger
    wf.add(t_name, t_type, t_ver, (0, 0), t_params, **t_extra)
    p, x = http("POST", f"{svc}/v1/intake/{path}", cred="service", body=body)
    wf.add("Classify (intake service)", "httpRequest", 4.2, (240, 0), p, **x)
    wf.add("One item per inquiry", "splitOut", 1, (480, 0), {"fieldToSplitOut": "items", "options": {}})
    wf.add(
        "Needs HubSpot?",
        "filter",
        2,
        (720, 0),
        condition(wf.id, "Needs HubSpot?", "['employer', 'candidate'].includes($json.route)"),
    )
    wf.add(
        "Route inquiry",
        "executeWorkflow",
        1.2,
        (960, 0),
        {
            "source": "database",
            "workflowId": {
                "__rl": True,
                "value": WF["route"],
                "mode": "id",
                "cachedResultName": "Route inquiry",
            },
            "mode": "each",
            "options": {"waitForSubWorkflow": False},
        },
    )
    wf.chain(t_name, "Classify (intake service)", "One item per inquiry", "Needs HubSpot?", "Route inquiry")
    return wf


def intake_webform(svc: str) -> Workflow:
    trigger = (
        "Website form",
        "webhook",
        2,
        {"httpMethod": "POST", "path": "inquiry/webform", "responseMode": "onReceived", "options": {}},
        {"webhookId": uid("webhook", "webform")},
    )
    body = "={{ JSON.stringify({ form: $json.body, secret: $json.query.secret || null }) }}"
    return intake("webform", "Intake: Website form", trigger, "webform", body, svc)


DEFAULT_GMAIL_QUERY = "in:inbox -category:promotions -category:social -category:updates -category:forums"


def intake_gmail(svc: str, query: str = DEFAULT_GMAIL_QUERY) -> Workflow:
    trigger = (
        "New Gmail message",
        "gmailTrigger",
        1.4,
        {
            "pollTimes": {"item": [{"mode": "everyMinute"}]},
            "authentication": "oAuth2",
            "event": "messageReceived",
            "simple": False,  # full parsed message: body text, headers, message id
            # readStatus "both": a teammate opening the email in Gmail first must not hide it from intake
            "filters": {"q": query, "readStatus": "both"},
            "options": {"downloadAttachments": False},
        },
        {"credentials": CRED["gmail"]},
    )
    body = "={{ JSON.stringify($json) }}"
    return intake("gmail", "Intake: Gmail", trigger, "gmail", body, svc)


def intake_whatsapp(svc: str) -> Workflow:
    trigger = (
        "WhatsApp messages",
        "whatsAppTrigger",
        1,
        {"updates": ["messages"], "options": {}},
        {"credentials": CRED["whatsapp_trigger"], "webhookId": uid("webhook", "whatsapp")},
    )
    body = "={{ JSON.stringify($json) }}"
    return intake("whatsapp", "Intake: WhatsApp", trigger, "whatsapp", body, svc)


# ------------------------------------------------------------------ route inquiry (HubSpot + Slack)

JS_PLAN = """
// Same plan whether we were called by an intake workflow or by the review page's webhook.
const j = $input.first().json;
return [{ json: j.body ?? j }];
"""

JS_FILL_BLANKS = """
// Only fill properties that are empty in HubSpot: never overwrite what sales typed.
const existing = $('Search contact').first().json.results[0];
const wanted = $('Plan').first().json.hubspot.contact.properties;
const properties = {};
for (const [key, value] of Object.entries(wanted)) {
  if (!existing.properties?.[key]) properties[key] = value;
}
return [{ json: { id: existing.id, properties, changed: Object.keys(properties).length > 0 } }];
"""

JS_CONTACT_ID = """
const created = $('Create contact').isExecuted ? $('Create contact').first().json.id : null;
const found = $('Search contact').first().json.results?.[0]?.id ?? null;
const id = created ?? found;
if (!id) throw new Error('No HubSpot contact id after search/create');
return [{ json: { contact_id: String(id) } }];
"""

JS_COMPANY_ID = """
let id = null;
if ($('Create company').isExecuted) id = $('Create company').first().json.id;
else if ($('Search company').isExecuted) id = $('Search company').first().json.results?.[0]?.id ?? null;
return [{ json: { company_id: id ? String(id) : null } }];
"""

JS_DEAL_BODY = """
const plan = $('Plan').first().json;
const contactId = $('Contact ID').first().json.contact_id;
const companyId = $('Company ID').first().json.company_id;
const types = plan.hubspot.deal.association_type_ids;
const assoc = (id, typeId) => ({ to: { id }, types: [{ associationCategory: 'HUBSPOT_DEFINED', associationTypeId: typeId }] });
const associations = [assoc(contactId, types.contact)];
if (companyId) associations.push(assoc(companyId, types.company));
return [{ json: { body: { properties: plan.hubspot.deal.properties, associations } } }];
"""

JS_DEAL_ID = """
const created = $('Create deal').isExecuted ? $('Create deal').first().json.id : null;
const found = $('Search deal').first().json.results?.[0]?.id ?? null;
return [{ json: { deal_id: String(created ?? found) } }];
"""

JS_NOTE = """
const plan = $('Plan').first().json;
const contactId = $('Contact ID').first().json.contact_id;
const companyId = $('Company ID').isExecuted ? $('Company ID').first().json.company_id : null;
const dealId = $('Deal ID').isExecuted ? $('Deal ID').first().json.deal_id : null;
const types = plan.hubspot.note.association_type_ids;
const assoc = (id, typeId) => ({ to: { id }, types: [{ associationCategory: 'HUBSPOT_DEFINED', associationTypeId: typeId }] });
const associations = [assoc(contactId, types.contact)];
if (companyId) associations.push(assoc(companyId, types.company));
if (dealId) associations.push(assoc(dealId, types.deal));
return [{
  json: {
    body: { properties: plan.hubspot.note.properties, associations },
    ids: { contact_id: contactId, company_id: companyId, deal_id: dealId },
  },
}];
"""


def route_inquiry(sales_channel: str) -> Workflow:
    wf = Workflow("route", "Route inquiry")
    base = "={{ " + P + ".hubspot.base_url }}"

    wf.add("Called by intake", "executeWorkflowTrigger", 1.1, (0, 0), {"inputSource": "passthrough"})
    wf.add(
        "Called by review page",
        "webhook",
        2,
        (0, 200),
        {
            "httpMethod": "POST",
            "path": "intake/route",
            "authentication": "headerAuth",
            "responseMode": "onReceived",
            "options": {},
        },
        webhookId=uid("webhook", "route"),
        credentials=CRED["callback"],
    )
    wf.add("Plan", "code", 2, (220, 100), code(JS_PLAN))
    wf.link("Called by intake", "Plan")
    wf.link("Called by review page", "Plan")
    wf.add(
        "Needs HubSpot?",
        "if",
        2,
        (440, 100),
        condition(wf.id, "Needs HubSpot?", "['employer', 'candidate'].includes($json.route)"),
    )
    wf.link("Plan", "Needs HubSpot?")

    # ---- contact: search -> update blanks | create
    p, x = http(
        "POST",
        base + "/crm/v3/objects/contacts/search",
        cred="hubspot",
        body="={{ JSON.stringify(" + P + ".hubspot.contact.search) }}",
    )
    wf.add("Search contact", "httpRequest", 4.2, (660, 100), p, **x)
    wf.link("Needs HubSpot?", "Search contact")
    wf.add(
        "Contact exists?",
        "if",
        2,
        (880, 100),
        condition(wf.id, "Contact exists?", "($json.results || []).length > 0"),
    )
    wf.link("Search contact", "Contact exists?")
    wf.add("Fill blanks only", "code", 2, (1100, 0), code(JS_FILL_BLANKS))
    wf.add(
        "Anything to update?", "if", 2, (1320, 0), condition(wf.id, "Anything to update?", "$json.changed")
    )
    p, x = http(
        "PATCH",
        base + "/crm/v3/objects/contacts/{{ $json.id }}",
        cred="hubspot",
        body="={{ JSON.stringify({ properties: $json.properties }) }}",
    )
    wf.add("Update contact", "httpRequest", 4.2, (1540, -60), p, **x)
    p, x = http(
        "POST",
        base + "/crm/v3/objects/contacts",
        cred="hubspot",
        body="={{ JSON.stringify({ properties: " + P + ".hubspot.contact.properties }) }}",
    )
    wf.add("Create contact", "httpRequest", 4.2, (1100, 200), p, **x)
    wf.add("Contact ID", "code", 2, (1760, 100), code(JS_CONTACT_ID))
    wf.link("Contact exists?", "Fill blanks only", 0)
    wf.link("Contact exists?", "Create contact", 1)
    wf.link("Fill blanks only", "Anything to update?")
    wf.link("Anything to update?", "Update contact", 0)
    wf.link("Anything to update?", "Contact ID", 1)
    wf.link("Update contact", "Contact ID")
    wf.link("Create contact", "Contact ID")

    # ---- employer: company + deal
    wf.add("Employer?", "if", 2, (1980, 100), condition(wf.id, "Employer?", P + ".route === 'employer'"))
    wf.link("Contact ID", "Employer?")
    wf.add(
        "Has company?", "if", 2, (2200, 0), condition(wf.id, "Has company?", "!!" + P + ".hubspot.company")
    )
    wf.link("Employer?", "Has company?", 0)
    p, x = http(
        "POST",
        base + "/crm/v3/objects/companies/search",
        cred="hubspot",
        body="={{ JSON.stringify(" + P + ".hubspot.company.search) }}",
    )
    wf.add("Search company", "httpRequest", 4.2, (2420, -100), p, **x)
    wf.add(
        "Company exists?",
        "if",
        2,
        (2640, -100),
        condition(wf.id, "Company exists?", "($json.results || []).length > 0"),
    )
    p, x = http(
        "PUT",
        base
        # v3, not v4: HubSpot ends v4 support on 2027-03-30 (no end date announced for v3).
        + "/crm/v3/objects/contacts/{{ $('Contact ID').first().json.contact_id }}/associations/companies/"
        "{{ $json.results[0].id }}/{{ " + P + ".hubspot.company.link_association_type_id }}",
        cred="hubspot",
    )
    wf.add("Link contact to company", "httpRequest", 4.2, (2860, -200), p, **x)
    create_company_body = (
        "={{ JSON.stringify({ properties: " + P + ".hubspot.company.properties, associations: [{ to: { id: "
        "$('Contact ID').first().json.contact_id }, types: [{ associationCategory: 'HUBSPOT_DEFINED', "
        "associationTypeId: " + P + ".hubspot.company.association_type_id }] }] }) }}"
    )
    p, x = http("POST", base + "/crm/v3/objects/companies", cred="hubspot", body=create_company_body)
    wf.add("Create company", "httpRequest", 4.2, (2860, 0), p, **x)
    wf.add("Company ID", "code", 2, (3080, 0), code(JS_COMPANY_ID))
    wf.link("Has company?", "Search company", 0)
    wf.link("Has company?", "Company ID", 1)
    wf.link("Search company", "Company exists?")
    wf.link("Company exists?", "Link contact to company", 0)
    wf.link("Company exists?", "Create company", 1)
    wf.link("Link contact to company", "Company ID")
    wf.link("Create company", "Company ID")

    deal_search = (
        "={{ JSON.stringify(" + P + ".hubspot.deal.search).replaceAll('__CONTACT_ID__', "
        "$('Contact ID').first().json.contact_id) }}"
    )
    p, x = http("POST", base + "/crm/v3/objects/deals/search", cred="hubspot", body=deal_search)
    wf.add("Search deal", "httpRequest", 4.2, (3300, 0), p, **x)
    wf.add(
        "Open deal exists?",
        "if",
        2,
        (3520, 0),
        condition(wf.id, "Open deal exists?", "($json.results || []).length > 0"),
    )
    wf.add("Deal body", "code", 2, (3740, 100), code(JS_DEAL_BODY))
    p, x = http(
        "POST", base + "/crm/v3/objects/deals", cred="hubspot", body="={{ JSON.stringify($json.body) }}"
    )
    wf.add("Create deal", "httpRequest", 4.2, (3960, 100), p, **x)
    wf.add("Deal ID", "code", 2, (4180, 0), code(JS_DEAL_ID))
    wf.link("Company ID", "Search deal")
    wf.link("Search deal", "Open deal exists?")
    wf.link("Open deal exists?", "Deal ID", 0)
    wf.link("Open deal exists?", "Deal body", 1)
    wf.chain("Deal body", "Create deal", "Deal ID")

    # ---- note, report back, alert
    wf.add("Build note", "code", 2, (4400, 200), code(JS_NOTE))
    wf.link("Employer?", "Build note", 1)
    wf.link("Deal ID", "Build note")
    p, x = http(
        "POST", base + "/crm/v3/objects/notes", cred="hubspot", body="={{ JSON.stringify($json.body) }}"
    )
    wf.add("Create note", "httpRequest", 4.2, (4620, 200), p, **x)
    report_body = "={{ JSON.stringify(Object.assign({}, $('Build note').first().json.ids, { execution_id: $execution.id })) }}"
    p, x = http("POST", "={{ " + P + ".callback_url }}", cred="service", body=report_body)
    wf.add("Tell intake service", "httpRequest", 4.2, (4840, 200), p, **x)
    wf.add(
        "Urgent employer?", "if", 2, (5060, 200), condition(wf.id, "Urgent employer?", P + ".alert === true")
    )
    p, x = slack_post(sales_channel, "={{ " + P + ".slack.text }}")
    wf.add("Alert sales on Slack", "slack", 2.2, (5280, 100), p, **x)
    wf.chain("Build note", "Create note", "Tell intake service", "Urgent employer?")
    wf.link("Urgent employer?", "Alert sales on Slack", 0)
    return wf


# ------------------------------------------------------------------ send reply


def send_reply(sender_name: str, phone_number_id: str) -> Workflow:
    wf = Workflow("send", "Send reply")
    body = "$('From review page').first().json.body"
    wf.add(
        "From review page",
        "webhook",
        2,
        (0, 0),
        {
            "httpMethod": "POST",
            "path": "intake/send-reply",
            "authentication": "headerAuth",
            "responseMode": "responseNode",
            "options": {},
        },
        webhookId=uid("webhook", "send-reply"),
        credentials=CRED["callback"],
    )
    # email inquiries carry the Gmail message id -> reply in that thread; web form leads get a new email
    route = (
        "={{ $json.body.channel === 'email' ? ($json.body.reply_to_message_id ? 'gmail_reply' : 'gmail_new')"
        " : $json.body.channel }}"
    )
    rule = lambda value: {  # noqa: E731
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"},
            "conditions": [
                {
                    "id": uid(wf.id, "rule", value),
                    "leftValue": route,
                    "rightValue": value,
                    "operator": {"type": "string", "operation": "equals"},
                }
            ],
            "combinator": "and",
        },
        "renameOutput": True,
        "outputKey": value,
    }
    wf.add(
        "Channel",
        "switch",
        3.2,
        (220, 0),
        {
            "rules": {"values": [rule("gmail_reply"), rule("gmail_new"), rule("whatsapp")]},
            "options": {"fallbackOutput": "extra", "renameFallbackOutput": "unsupported"},
        },
    )
    gmail_options = {"appendAttribution": False, "senderName": sender_name}
    wf.add(
        "Reply in Gmail thread",
        "gmail",
        2.1,
        (460, -200),
        {
            "authentication": "oAuth2",
            "resource": "message",
            "operation": "reply",
            "messageId": "={{ " + body + ".reply_to_message_id }}",
            "emailType": "text",
            "message": "={{ " + body + ".body }}",
            "options": {**gmail_options, "replyToSenderOnly": True},
        },
        credentials=CRED["gmail"],
    )
    wf.add(
        "Send new Gmail",
        "gmail",
        2.1,
        (460, -60),
        {
            "authentication": "oAuth2",
            "resource": "message",
            "operation": "send",
            "sendTo": "={{ " + body + ".to }}",
            "subject": "={{ " + body + ".subject }}",
            "emailType": "text",
            "message": "={{ " + body + ".body }}",
            "options": gmail_options,
        },
        credentials=CRED["gmail"],
    )
    wf.add(
        "Send WhatsApp",
        "whatsApp",
        1,
        (460, 80),
        {
            "resource": "message",
            "operation": "send",
            "phoneNumberId": phone_number_id,
            "recipientPhoneNumber": "={{ " + body + ".to }}",
            "messageType": "text",
            "textBody": "={{ " + body + ".body }}",
            "additionalFields": {},
        },
        credentials=CRED["whatsapp"],
    )
    wf.add(
        "Sent",
        "respondToWebhook",
        1.1,
        (700, -60),
        {
            "respondWith": "json",
            "responseBody": "={{ JSON.stringify({ ok: true, channel: "
            + body
            + ".channel, draft_id: "
            + body
            + ".draft_id }) }}",
            "options": {},
        },
    )
    wf.add(
        "Unsupported channel",
        "respondToWebhook",
        1.1,
        (460, 220),
        {
            "respondWith": "json",
            "responseBody": "={{ JSON.stringify({ ok: false, error: 'Unsupported channel: ' + $json.body.channel }) }}",
            "options": {"responseCode": 400},
        },
    )
    wf.link("From review page", "Channel")
    wf.link("Channel", "Reply in Gmail thread", 0)
    wf.link("Channel", "Send new Gmail", 1)
    wf.link("Channel", "Send WhatsApp", 2)
    wf.link("Channel", "Unsupported channel", 3)
    for sender in ("Reply in Gmail thread", "Send new Gmail", "Send WhatsApp"):
        wf.link(sender, "Sent")
    return wf


# ------------------------------------------------------------------ error handler


def error_handler(svc: str, ops_channel: str) -> Workflow:
    wf = Workflow("error", "Error handler", error_workflow=False)
    wf.add("On workflow error", "errorTrigger", 1, (0, 0), {})
    p, x = http("POST", f"{svc}/v1/failures", cred="service", body="={{ JSON.stringify($json) }}")
    wf.add("Log to intake service", "httpRequest", 4.2, (240, -80), p, **x)
    e = "$('On workflow error').first().json"
    text = (
        "=:warning: n8n workflow *{{ "
        + e
        + ".workflow.name }}* failed at *{{ "
        + e
        + ".execution.lastNodeExecuted }}*\n"
        "{{ " + e + ".execution.error.message }}\n{{ " + e + ".execution.url || '' }}"
    )
    p, x = slack_post(ops_channel, text)
    wf.add("Alert ops on Slack", "slack", 2.2, (240, 80), p, **x)
    wf.link("On workflow error", "Log to intake service")
    wf.link("On workflow error", "Alert ops on Slack")
    return wf


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--service-url", default="http://leadflow:8000", help="How n8n reaches the intake service"
    )
    ap.add_argument(
        "--gmail-sender-name", default="Recruitment Team", help="Display name on replies sent from Gmail"
    )
    ap.add_argument(
        "--gmail-query", default=DEFAULT_GMAIL_QUERY, help="Gmail search: which inbox mail is an inquiry"
    )
    ap.add_argument("--whatsapp-phone-number-id", default="REPLACE_WITH_PHONE_NUMBER_ID")
    ap.add_argument("--sales-channel", default="#sales")
    ap.add_argument("--ops-channel", default="#ops")
    ap.add_argument("--out", type=Path, default=Path(__file__).parent / "workflows")
    a = ap.parse_args()
    svc = a.service_url.rstrip("/")

    workflows = {
        "intake-webform.json": intake_webform(svc),
        "intake-gmail.json": intake_gmail(svc, a.gmail_query),
        "intake-whatsapp.json": intake_whatsapp(svc),
        "route-inquiry.json": route_inquiry(a.sales_channel),
        "send-reply.json": send_reply(a.gmail_sender_name, a.whatsapp_phone_number_id),
        "error-handler.json": error_handler(svc, a.ops_channel),
    }
    a.out.mkdir(parents=True, exist_ok=True)
    for filename, wf in workflows.items():
        (a.out / filename).write_text(json.dumps(wf.json(), indent=2, ensure_ascii=False) + "\n")
        print(f"wrote {a.out / filename}  ({len(wf.nodes)} nodes)")


if __name__ == "__main__":
    main()
