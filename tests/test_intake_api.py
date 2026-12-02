"""The /v1 endpoints n8n calls: intake per channel, the routed callback, the failure log."""

import json
from pathlib import Path

from sqlalchemy import select

from recruit_intake.models import FailedRun

from .conftest import SVC, basic_auth, submit_form

FIXTURES = Path(__file__).parent / "fixtures"


async def test_requires_service_key(client):
    resp = await client.post("/v1/intake/webform", json={"form": {"message": "hi"}})
    assert resp.status_code == 401
    resp = await client.post(
        "/v1/intake/webform", json={"form": {"message": "hi"}}, headers={"X-API-Key": "nope"}
    )
    assert resp.status_code == 401


async def test_rejects_wrong_form_secret(client):
    resp = await client.post(
        "/v1/intake/webform", json={"form": {"message": "hi"}, "secret": "x"}, headers=SVC
    )
    assert resp.status_code == 403


async def test_urgent_employer_plan(client):
    resp = await submit_form(
        client,
        name="Dan Okafor",
        email="Dan@Northwind.example",
        company="Northwind Logistics",
        message="URGENT need 2 drivers",
    )
    assert resp.status_code == 200, resp.text
    [plan] = resp.json()["items"]
    assert plan["route"] == "employer" and plan["duplicate"] is False
    assert plan["lead"]["email"] == "dan@northwind.example"
    assert plan["alert"] is True and "Northwind Logistics" in plan["slack"]["text"]
    assert plan["callback_url"] == f"http://intake:8000/v1/inquiries/{plan['inquiry_id']}/routed"
    assert plan["draft_id"] is not None

    hs = plan["hubspot"]
    assert hs["contact"]["properties"] == {
        "email": "dan@northwind.example",
        "firstname": "Dan",
        "lastname": "Okafor",
        "company": "Northwind Logistics",
    }
    assert hs["company"]["properties"] == {"name": "Northwind Logistics", "domain": "northwind.example"}
    assert hs["deal"]["properties"] == {
        "dealname": "Northwind Logistics - Forklift Driver",
        "pipeline": "recruitment",
        "dealstage": "new",
    }
    deal_filters = hs["deal"]["search"]["filterGroups"][0]["filters"]
    assert {
        "propertyName": "associations.contact",
        "operator": "EQ",
        "value": "__CONTACT_ID__",
    } in deal_filters
    assert {"propertyName": "hs_is_closed", "operator": "EQ", "value": "false"} in deal_filters


async def test_candidate_plan_has_no_company_deal_or_alert(client):
    resp = await submit_form(
        client, name="Priya", email="priya@gmail.com", message="CV attached, looking for work"
    )
    [plan] = resp.json()["items"]
    assert plan["route"] == "candidate"
    assert plan["hubspot"]["company"] is None and plan["hubspot"]["deal"] is None
    assert plan["alert"] is False and plan["slack"] is None


async def test_spam_needs_nothing_from_n8n(client):
    resp = await submit_form(client, email="k@rankboost.example", message="Boost your SEO now")
    [plan] = resp.json()["items"]
    assert plan["route"] == "spam" and plan["hubspot"] is None and plan["draft_id"] is None


async def test_redelivery_is_skipped_once_routed(client, services):
    payload = dict(email="a@b.example", message="Need 3 drivers", submission_id="form-77")
    [first] = (await submit_form(client, **payload)).json()["items"]
    # Before n8n reports back, a redelivery is routed again (HubSpot steps are search-first).
    [again] = (await submit_form(client, **payload)).json()["items"]
    assert again["duplicate"] is True and again["route"] == "employer"

    resp = await client.post(
        first["callback_url"].replace("http://intake:8000", ""),
        json={"contact_id": "11", "deal_id": "33"},
        headers=SVC,
    )
    assert resp.status_code == 200
    [later] = (await submit_form(client, **payload)).json()["items"]
    assert later["route"] == "skip"
    assert len(services.classifier.calls) == 1  # classified once

    inquiry = (await client.get(f"/api/inquiries/{first['inquiry_id']}", headers=basic_auth())).json()
    assert (inquiry["status"], inquiry["hubspot_contact_id"], inquiry["hubspot_deal_id"]) == (
        "routed",
        "11",
        "33",
    )


async def test_low_confidence_goes_to_review(client):
    [plan] = (
        await submit_form(client, email="acc@finch.example", message="Please resend invoice 4471")
    ).json()["items"]
    assert plan["route"] == "review" and plan["hubspot"] is None and plan["draft_id"] is None


async def test_classification_failure_is_logged_and_retryable(client, app, services):
    services.classifier.fail_with = TimeoutError("Gemini timed out")
    resp = await submit_form(client, email="a@b.example", message="Need drivers")
    assert resp.status_code == 502
    [failure] = resp.json()["detail"]["failures"]
    assert "Gemini timed out" in failure["error"]

    async with app.state.sessionmaker() as s:
        [run] = (await s.scalars(select(FailedRun))).all()
    assert (run.origin, run.step, run.inquiry_id) == ("service", "classify", failure["inquiry_id"])

    # n8n's node retry sends the same message again; it is classified this time.
    services.classifier.fail_with = None
    [plan] = (await submit_form(client, email="a@b.example", message="Need drivers")).json()["items"]
    assert plan["route"] == "employer" and plan["inquiry_id"] == failure["inquiry_id"]


async def test_whatsapp_trigger_item(client):
    item = {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": "123"},
        "contacts": [{"wa_id": "447700900123", "profile": {"name": "Priya"}}],
        "messages": [
            {
                "id": "wamid.1",
                "from": "447700900123",
                "type": "text",
                "text": {"body": "CV: forklift licence"},
            }
        ],
        "field": "messages",
    }
    [plan] = (await client.post("/v1/intake/whatsapp", json=item, headers=SVC)).json()["items"]
    assert plan["source"] == "whatsapp" and plan["lead"]["phone"] == "+447700900123"
    groups = plan["hubspot"]["contact"]["search"]["filterGroups"]
    assert [g["filters"][0]["propertyName"] for g in groups] == ["phone", "mobilephone"]

    drafts = (await client.get("/api/drafts", headers=basic_auth())).json()
    assert (drafts[0]["channel"], drafts[0]["to_address"]) == ("whatsapp", "447700900123")

    status_only = {"statuses": [{"id": "wamid.0", "status": "read"}], "field": "messages"}
    assert (await client.post("/v1/intake/whatsapp", json=status_only, headers=SVC)).json() == {"items": []}


async def test_gmail_item(client, services):
    item = json.loads((FIXTURES / "gmail_employer.json").read_text())
    [plan] = (await client.post("/v1/intake/gmail", json=item, headers=SVC)).json()["items"]
    assert plan["source"] == "email" and plan["lead"]["email"] == "dan.okafor@northwind.example"
    [draft] = (await client.get("/api/drafts", headers=basic_auth())).json()
    assert (draft["channel"], draft["to_address"]) == ("email", "dan.okafor@northwind.example")

    # approving replies in the Gmail thread
    await client.post(f"/api/drafts/{draft['id']}/approve", headers=basic_auth())
    assert services.n8n.sent[0]["reply_to_message_id"] == "18c2f4a9b7e1d001"

    own = {**item, "id": "x2", "from": {"value": [{"address": "hello@agency.example", "name": "Team"}]}}
    assert (await client.post("/v1/intake/gmail", json=own, headers=SVC)).json() == {"items": []}
    simplified = {"id": "x3", "snippet": "hi"}  # no body: trigger had Simplify on
    resp = await client.post(
        "/v1/intake/gmail", json={k: v for k, v in simplified.items() if k != "id"}, headers=SVC
    )
    assert resp.status_code == 422


async def test_n8n_error_trigger_payload_is_logged(client):
    payload = {
        "execution": {
            "id": "231",
            "url": "https://n8n.agency.example/workflow/routeInquiry0001/executions/231",
            "error": {"message": "Slack error response: invalid_auth", "stack": "Error: ..."},
            "lastNodeExecuted": "Alert sales on Slack",
            "mode": "integrated",
        },
        "workflow": {"id": "routeInquiry0001", "name": "Route inquiry"},
    }
    resp = await client.post("/v1/failures", json=payload, headers=SVC)
    assert resp.status_code == 201
    [run] = (await client.get("/api/failed-runs", headers=basic_auth())).json()
    assert (run["origin"], run["workflow_name"], run["step"], run["execution_id"]) == (
        "n8n",
        "Route inquiry",
        "Alert sales on Slack",
        "231",
    )
    resolved = await client.post(f"/api/failed-runs/{run['id']}/resolve", headers=basic_auth())
    assert resolved.json()["resolved"] is True
    assert (await client.get("/api/failed-runs", headers=basic_auth())).json() == []
