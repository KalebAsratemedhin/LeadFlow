"""In-memory stand-in for the parts of the HubSpot CRM API the app uses.

Plugged in through httpx.MockTransport, so HubSpotClient runs unmodified and tests can
assert on the resulting CRM state (e.g. "still exactly one contact").
"""

import itertools
import json
import re
from collections import defaultdict
from typing import Any

import httpx


class FakeHubSpot:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        # (from_type, from_id) -> set of (to_type, to_id)
        self.assoc: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
        self.requests: list[tuple[str, str]] = []
        self.fail_next: int = 0  # return 500 for the next N requests
        self._ids = itertools.count(1001)

    # ---------------------------------------------------------------- helpers for tests

    def all(self, obj: str) -> list[dict[str, Any]]:
        return list(self.objects[obj].values())

    def associated(self, obj: str, obj_id: str, to: str) -> set[str]:
        return {tid for ttype, tid in self.assoc[(obj, obj_id)] if ttype == to}

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url="https://api.hubapi.com", transport=httpx.MockTransport(self.handle)
        )

    # ---------------------------------------------------------------- transport

    def _link(self, a_type: str, a_id: str, b_type: str, b_id: str) -> None:
        self.assoc[(a_type, a_id)].add((b_type, b_id))
        self.assoc[(b_type, b_id)].add((a_type, a_id))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(500, json={"message": "simulated outage"})
        body = json.loads(request.content) if request.content else {}
        path = request.url.path

        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/search", path):
            return httpx.Response(200, json={"results": self._search(m[1], body)})
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)", path):
            assert request.method == "POST"
            return httpx.Response(201, json=self._create(m[1], body))
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/(\d+)", path):
            assert request.method == "PATCH"
            obj = self.objects[m[1]][m[2]]
            obj["properties"].update(body.get("properties") or {})
            return httpx.Response(200, json=obj)
        if m := re.fullmatch(r"/crm/v4/objects/(\w+)/(\d+)/associations/default/(\w+)/(\d+)", path):
            self._link(m[1], m[2], m[3], m[4])
            return httpx.Response(200, json={"status": "COMPLETE"})
        return httpx.Response(404, json={"message": f"fake has no route for {request.method} {path}"})

    def _create(self, obj: str, body: dict[str, Any]) -> dict[str, Any]:
        obj_id = str(next(self._ids))
        props = dict(body.get("properties") or {})
        if obj == "deals":
            props.setdefault("hs_is_closed", "false")
        record = {"id": obj_id, "properties": props}
        self.objects[obj][obj_id] = record
        for a in body.get("associations") or []:
            to_id = a["to"]["id"]
            to_type = next(t for t, objs in self.objects.items() if to_id in objs)
            self._link(obj, obj_id, to_type, to_id)
        return record

    def _search(self, obj: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for record in self.objects[obj].values():
            for group in body.get("filterGroups") or [{}]:
                if all(self._match(obj, record, f) for f in group.get("filters") or []):
                    out.append(record)
                    break
        return out[: body.get("limit", 10)]

    def _match(self, obj: str, record: dict[str, Any], f: dict[str, Any]) -> bool:
        assert f["operator"] == "EQ", f
        prop, value = f["propertyName"], str(f["value"])
        if prop.startswith("associations."):
            return value in self.associated(obj, record["id"], prop.split(".", 1)[1] + "s")
        actual = record["properties"].get(prop)
        return actual is not None and str(actual).lower() == value.lower()
