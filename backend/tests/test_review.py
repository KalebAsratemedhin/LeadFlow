"""Dashboard actions: approve/reject drafts (sent via n8n), resolve low-confidence inquiries, retry failures."""

from .conftest import ADMIN_TOKEN, DASH, submit_form


async def make_draft(client) -> dict:
    await submit_form(client, email="dan@northwind.example", subject="Drivers", message="Need drivers")
    [draft] = (await client.get("/api/drafts", headers=DASH)).json()
    return draft


async def test_bearer_token_for_scripts(anon):
    assert (await anon.get("/api/drafts")).status_code == 401
    assert (await anon.get("/api/drafts", headers={"Authorization": "Bearer wrong"})).status_code == 401
    bearer = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
    assert (await anon.get("/api/drafts", headers=bearer)).status_code == 200


async def test_edit_then_approve_sends_through_n8n(client, services):
    draft = await make_draft(client)
    assert draft["subject"] == "Re: Drivers"
    await client.patch(f"/api/drafts/{draft['id']}", json={"body": "Edited reply"}, headers=DASH)

    resp = await client.post(f"/api/drafts/{draft['id']}/approve", headers=DASH)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "sent" and resp.json()["reviewed_by"] == "sam"
    assert services.n8n.sent == [
        {
            "channel": "email",
            "to": "dan@northwind.example",
            "subject": "Re: Drivers",
            "body": "Edited reply",
            "draft_id": draft["id"],
            "inquiry_id": draft["inquiry_id"],
            "reply_to_message_id": None,  # web form inquiry: new email, not a thread reply
        }
    ]
    again = await client.post(f"/api/drafts/{draft['id']}/approve", headers=DASH)
    assert again.status_code == 502 and "already sent" in again.text


async def test_n8n_send_failure_keeps_draft_retryable(client, services):
    draft = await make_draft(client)
    services.n8n.fail = "n8n returned 500: SMTP auth failed"
    assert (await client.post(f"/api/drafts/{draft['id']}/approve", headers=DASH)).status_code == 502
    [d] = (await client.get("/api/drafts?status=send_failed", headers=DASH)).json()
    assert "SMTP auth failed" in d["error"]

    services.n8n.fail = None
    assert (await client.post(f"/api/drafts/{draft['id']}/approve", headers=DASH)).status_code == 200


async def test_resolve_review_routes_through_n8n(client, services):
    [plan] = (await submit_form(client, email="acc@finch.example", message="Resend invoice 4471")).json()[
        "items"
    ]
    resp = await client.post(
        f"/api/inquiries/{plan['inquiry_id']}/resolve-review", json={"type": "employer"}, headers=DASH
    )
    assert resp.status_code == 200, resp.text
    [routed] = services.n8n.routed
    assert routed["route"] == "employer" and routed["hubspot"]["deal"] is not None
    assert routed["draft_id"] is not None


async def test_resolve_review_rolls_back_if_n8n_is_down(client, services):
    [plan] = (await submit_form(client, email="acc@finch.example", message="Resend invoice 4471")).json()[
        "items"
    ]
    services.n8n.fail = "connection refused"
    resp = await client.post(
        f"/api/inquiries/{plan['inquiry_id']}/resolve-review",
        json={"type": "candidate"},
        headers=DASH,
    )
    assert resp.status_code == 409
    inquiry = (await client.get(f"/api/inquiries/{plan['inquiry_id']}", headers=DASH)).json()
    assert inquiry["status"] == "review"  # still waiting, can be tried again


async def test_retry_failed_classification(client, services):
    services.classifier.fail_with = RuntimeError("quota exceeded")
    resp = await submit_form(client, email="a@b.example", message="Need drivers")
    inquiry_id = resp.json()["detail"]["failures"][0]["inquiry_id"]

    services.classifier.fail_with = None
    resp = await client.post(f"/api/inquiries/{inquiry_id}/retry", headers=DASH)
    assert resp.status_code == 200 and resp.json()["status"] == "classified"
    assert services.n8n.routed[0]["inquiry_id"] == inquiry_id


async def test_csrf_guard_on_cookie_writes(client, services):
    draft = await make_draft(client)
    url = f"/api/drafts/{draft['id']}/approve"
    assert (await client.post(url, headers={"Origin": "https://evil.example"})).status_code == 403
    assert (await client.post(url)).status_code == 403  # no Origin/Referer at all
    assert services.n8n.sent == []
    assert (await client.post(url, headers=DASH)).status_code == 200
