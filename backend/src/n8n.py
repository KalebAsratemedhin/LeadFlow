"""Calls from the service into n8n webhooks (sending approved replies, resuming reviewed inquiries)."""

from typing import Any

import httpx


class N8nError(Exception):
    pass


class N8nClient:
    def __init__(
        self, send_reply_url: str, route_url: str, secret: str, http: httpx.AsyncClient | None = None
    ) -> None:
        self._send_reply_url = send_reply_url
        self._route_url = route_url
        self._http = http or httpx.AsyncClient(timeout=60.0)
        self._headers = {"X-Intake-Secret": secret}

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self._http.post(url, json=payload, headers=self._headers)
        except httpx.HTTPError as exc:
            raise N8nError(f"Could not reach n8n at {url}: {exc}") from exc
        if resp.status_code >= 400:
            raise N8nError(f"n8n returned {resp.status_code}: {resp.text[:500]}")
        try:
            return resp.json()
        except ValueError:
            return {}

    async def send_reply(
        self,
        *,
        channel: str,
        to: str,
        subject: str | None,
        body: str,
        draft_id: int,
        inquiry_id: int,
        reply_to_message_id: str | None = None,
    ) -> dict[str, Any]:
        """The "Send reply" workflow sends by Gmail or WhatsApp and answers when done.

        With `reply_to_message_id` (a Gmail message id) Gmail replies in that thread;
        without it (e.g. a web form inquiry) it sends a new email.
        """
        return await self._post(
            self._send_reply_url,
            {
                "channel": channel,
                "to": to,
                "subject": subject,
                "body": body,
                "draft_id": draft_id,
                "inquiry_id": inquiry_id,
                "reply_to_message_id": reply_to_message_id,
            },
        )

    async def route(self, plan: dict[str, Any]) -> None:
        """Hand a reviewed inquiry to the "Route inquiry" workflow."""
        await self._post(self._route_url, plan)
