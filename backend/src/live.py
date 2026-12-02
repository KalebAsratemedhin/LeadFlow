"""Live updates for the admin dashboard over a WebSocket.

Every database commit that touches an inquiry, draft or failure is published to the connected
dashboards as {"type": "changed", "inquiries": [ids], "created": [ids], "failures": bool}. The
dashboard then refetches what it shows. Changes are picked up from the SQLAlchemy session, so every
code path (n8n callbacks, intake, dashboard actions) is covered without publishing by hand.

Auth: the session cookie belongs to the dashboard's origin and the Next.js proxy can't carry a
WebSocket, so the dashboard first gets a one-time ticket through the proxy (POST /api/live/ticket,
cookie-authenticated), then connects straight to this service with it (GET /api/live?ticket=...).

The hub is in memory: one backend process. With several workers, publish through Postgres
LISTEN/NOTIFY or Redis instead.
"""

import asyncio
import contextlib
import logging
import secrets
import time
from asyncio import FIRST_COMPLETED
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel
from sqlalchemy import event
from sqlalchemy.orm import Session

from .accounts import user_for_token
from .config import Settings
from .models import Draft, FailedRun, Inquiry
from .security import SESSION_COOKIE, CurrentUser, SettingsDep

log = logging.getLogger("leadflow.live")

TICKET_TTL = 30  # seconds to open the socket after getting a ticket
PING_EVERY = 25  # keeps proxies and tunnels from closing an idle socket; also rechecks the session
QUEUE_SIZE = 100


class Hub:
    def __init__(self) -> None:
        self.queues: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_SIZE)
        self.queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.queues.discard(queue)

    def publish(self, message: dict[str, Any]) -> None:
        for queue in list(self.queues):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:  # a stuck client: tell it to reload everything instead
                with contextlib.suppress(asyncio.QueueEmpty):
                    while True:
                        queue.get_nowait()
                queue.put_nowait({"type": "resync"})


hub = Hub()


# ------------------------------------------------------------------ change capture

_KEY = "leadflow.live"


@event.listens_for(Session, "after_flush")
def _collect(session: Session, _ctx: Any) -> None:
    changes = session.info.setdefault(_KEY, {"inquiries": set(), "created": set(), "failures": False})
    for obj in (*session.new, *session.dirty, *session.deleted):
        if isinstance(obj, Inquiry):
            changes["inquiries"].add(obj.id)
            if obj in session.new:
                changes["created"].add(obj.id)
        elif isinstance(obj, Draft):
            changes["inquiries"].add(obj.inquiry_id)
        elif isinstance(obj, FailedRun):
            changes["failures"] = True
            if obj.inquiry_id:
                changes["inquiries"].add(obj.inquiry_id)


@event.listens_for(Session, "after_commit")
def _publish(session: Session) -> None:
    changes = session.info.pop(_KEY, None)
    if not changes or not hub.queues:
        return
    inquiries = sorted(i for i in changes["inquiries"] if i is not None)
    if inquiries or changes["failures"]:
        hub.publish(
            {
                "type": "changed",
                "inquiries": inquiries,
                "created": sorted(changes["created"]),
                "failures": changes["failures"],
            }
        )


@event.listens_for(Session, "after_rollback")
def _discard(session: Session) -> None:
    session.info.pop(_KEY, None)


# ------------------------------------------------------------------ tickets


@dataclass
class Ticket:
    session_token: str
    expires: float


_tickets: dict[str, Ticket] = {}


def issue_ticket(session_token: str) -> str:
    now = time.monotonic()
    for key in [k for k, t in _tickets.items() if t.expires < now]:
        del _tickets[key]
    ticket = secrets.token_urlsafe(32)
    _tickets[ticket] = Ticket(session_token, now + TICKET_TTL)
    return ticket


def redeem_ticket(ticket: str) -> str | None:
    """The session token behind a ticket. Each ticket works once."""
    found = _tickets.pop(ticket, None)
    return found.session_token if found and found.expires >= time.monotonic() else None


def socket_url(settings: Settings) -> str:
    parts = urlsplit(settings.public_base_url.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}{parts.path}/api/live"


# ------------------------------------------------------------------ routes

router = APIRouter(prefix="/api/live", tags=["admin dashboard"])


class TicketOut(BaseModel):
    ticket: str
    url: str


@router.post("/ticket")
async def ticket(request: Request, _user: CurrentUser, settings: SettingsDep) -> TicketOut:
    """A one-time ticket for opening the live socket (valid for 30 seconds)."""
    return TicketOut(ticket=issue_ticket(request.cookies[SESSION_COOKIE]), url=socket_url(settings))


@router.websocket("")
async def live(websocket: WebSocket, settings: SettingsDep, ticket: str = "") -> None:
    # Browsers always send Origin on a WebSocket: only the dashboard may connect.
    origin = urlsplit(websocket.headers.get("origin", "")).netloc
    token = redeem_ticket(ticket) if ticket else None
    if origin != urlsplit(settings.dashboard_url).netloc or token is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    queue = hub.subscribe()
    receiver = asyncio.create_task(_drain(websocket))  # finishes when the browser goes away
    try:
        await websocket.send_json({"type": "hello"})
        while True:
            getter = asyncio.ensure_future(queue.get())
            done, _ = await asyncio.wait({getter, receiver}, timeout=PING_EVERY, return_when=FIRST_COMPLETED)
            if receiver in done:
                getter.cancel()
                return
            if getter in done:
                await websocket.send_json(getter.result())
                continue
            getter.cancel()
            if not await _still_signed_in(websocket, token):  # signed out or expired meanwhile
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
            await websocket.send_json({"type": "ping"})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.unsubscribe(queue)
        receiver.cancel()


async def _still_signed_in(websocket: WebSocket, token: str) -> bool:
    async with websocket.app.state.sessionmaker() as db:
        return await user_for_token(db, token) is not None


async def _drain(websocket: WebSocket) -> None:
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            await websocket.receive_text()
