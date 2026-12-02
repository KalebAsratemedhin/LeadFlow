"""Live dashboard updates over a WebSocket.

These run the app inside Starlette's TestClient (its own event loop and thread), because the socket,
the HTTP calls that change data and the hub they publish through must share one loop.
"""

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.accounts import upsert_user
from src.config import get_settings
from src.db import Base, Database
from src.main import create_app

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD, DASH, FORM_SECRET, SVC


@pytest.fixture
def live_client(settings, services):
    db = Database(settings.database_url)
    app = create_app(settings, services, db)
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app, base_url="https://testserver") as tc:

        async def prepare() -> None:
            async with db.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with db.sessionmaker() as session:
                await upsert_user(session, ADMIN_EMAIL, ADMIN_PASSWORD, "sam")

        tc.portal.call(prepare)
        yield tc
        tc.portal.call(db.dispose)


def sign_in(tc: TestClient) -> None:
    resp = tc.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, headers=DASH)
    assert resp.status_code == 200, resp.text


def get_ticket(tc: TestClient) -> dict:
    resp = tc.post("/api/live/ticket", headers=DASH)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_new_inquiry_is_pushed(live_client):
    sign_in(live_client)
    t = get_ticket(live_client)
    assert t["url"] == "wss://intake.example/api/live"

    with live_client.websocket_connect(f"/api/live?ticket={t['ticket']}", headers=DASH) as ws:
        assert ws.receive_json() == {"type": "hello"}
        form = {"name": "Dana", "email": "dana@acme.example", "message": "We need forklift drivers"}
        resp = live_client.post("/v1/intake/webform", json={"form": form, "secret": FORM_SECRET}, headers=SVC)
        assert resp.status_code == 200, resp.text
        [plan] = resp.json()["items"]

        # Intake commits more than once (stored, then classified): the first event announces it as new.
        msg = ws.receive_json()
        assert msg == {
            "type": "changed",
            "inquiries": [plan["inquiry_id"]],
            "created": [plan["inquiry_id"]],
            "failures": False,
        }


def test_ticket_requires_sign_in(live_client):
    assert live_client.post("/api/live/ticket", headers=DASH).status_code == 401


@pytest.mark.parametrize("case", ["no ticket", "wrong origin", "reused ticket"])
def test_socket_rejected(live_client, case):
    sign_in(live_client)
    ticket = get_ticket(live_client)["ticket"]
    headers = DASH
    if case == "no ticket":
        ticket = ""
    elif case == "wrong origin":
        headers = {"Origin": "https://evil.example"}
    else:
        with live_client.websocket_connect(f"/api/live?ticket={ticket}", headers=DASH) as ws:
            ws.receive_json()

    with pytest.raises(WebSocketDisconnect) as exc:
        with live_client.websocket_connect(f"/api/live?ticket={ticket}", headers=headers) as ws:
            ws.receive_json()
    assert exc.value.code == 1008
