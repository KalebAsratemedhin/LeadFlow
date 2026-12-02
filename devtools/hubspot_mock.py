"""A tiny stand-in for the HubSpot CRM API, for local end-to-end runs of the n8n workflows.

uvicorn devtools.hubspot_mock:app --port 8090
GET /_state  -> every object and association created so far
POST /_reset -> clear
"""

import httpx
from fastapi import FastAPI, Request, Response

from .fake_hubspot import FakeHubSpot

app = FastAPI(title="HubSpot mock")
crm = FakeHubSpot()


@app.get("/_state")
def state() -> dict:
    return {
        "objects": {k: list(v.values()) for k, v in crm.objects.items()},
        "associations": {f"{a}/{b}": sorted(f"{t}/{i}" for t, i in v) for (a, b), v in crm.assoc.items()},
        "requests": [f"{m} {p}" for m, p in crm.requests],
    }


@app.post("/_reset")
def reset() -> dict:
    crm.__init__()
    return {"ok": True}


@app.api_route("/crm/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def proxy(request: Request) -> Response:
    if not request.headers.get("authorization", "").startswith("Bearer "):
        return Response('{"message":"missing bearer token"}', status_code=401, media_type="application/json")
    req = httpx.Request(request.method, str(request.url), content=await request.body())
    resp = crm.handle(req)
    return Response(resp.content, status_code=resp.status_code, media_type="application/json")
