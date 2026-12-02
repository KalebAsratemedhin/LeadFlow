#!/usr/bin/env python3
"""Load the workflows and credentials into a hosted n8n (e.g. on Render) through its REST API, and publish them.

    uv run --project backend python devtools/n8n_remote_setup.py   # from the repo root

Reads backend/.env:
  N8N_URL            the hosted n8n, e.g. https://n8n-xxxx.onrender.com (docker compose also sends
                     the backend's route/send-reply calls there; set N8N_BASE_URL to it too for links)
  N8N_API_KEY        n8n > Settings > n8n API > Create an API key
  CALLBACK_BASE_URL  how the hosted n8n reaches LeadFlow: a public https URL (deployment or tunnel)
plus the same credential values as n8n_dev_setup.py.

The API gives every workflow and credential its own ID, so the fixed IDs from build_workflows.py are
mapped to the instance's IDs. Existing items are matched by name and updated, so re-running is safe.
Gmail is only created when missing (the API can't tell whether it is signed in to Google), so a
connected Gmail credential is never overwritten. Sign in on it in n8n and publish "Intake: Gmail" yourself.
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from n8n_dev_setup import ROOT, build_args, dev_credentials, env, gmail_credential

sys.path.insert(0, str(ROOT / "n8n"))
from build_workflows import WF  # noqa: E402

# Fields the public API accepts when creating or replacing a workflow (the rest are read-only).
WORKFLOW_FIELDS = ("name", "nodes", "connections", "settings")


class N8n:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base = base_url.rstrip("/") + "/api/v1"
        self.key = api_key

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "X-N8N-API-KEY": self.key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:500]
            sys.exit(f"n8n API {method} {path} -> {err.code}: {detail}")
        return json.loads(raw) if raw else {}

    def list(self, path: str) -> list[dict]:
        items, cursor = [], None
        while True:
            page = self.call("GET", f"{path}?limit=250" + (f"&cursor={cursor}" if cursor else ""))
            items += page.get("data", [])
            cursor = page.get("nextCursor")
            if not cursor:
                return items


def sync_credentials(api: N8n, creds: list[dict], gmail: dict) -> dict[str, str]:
    """Create or update each credential; returns {build ID: instance ID}."""
    existing = {(c["name"], c["type"]): c["id"] for c in api.list("/credentials")}
    ids = {}
    for cred in [*creds, gmail]:
        body = {"name": cred["name"], "type": cred["type"], "data": cred["data"]}
        found = existing.get((cred["name"], cred["type"]))
        if found and cred is gmail:
            print(f"  {cred['name']}: exists, left as is (it may be signed in to Google)")
        elif found:
            api.call("PATCH", f"/credentials/{found}", body)
            print(f"  {cred['name']}: updated")
        else:
            found = api.call("POST", "/credentials", body)["id"]
            print(f"  {cred['name']}: created")
        ids[cred["id"]] = found
    return ids


def sync_workflows(api: N8n, built: Path, cred_ids: dict[str, str], publish: list[str]) -> None:
    """Create or replace each workflow with IDs mapped to this instance, publishing those in `publish`."""
    files = {json.loads(p.read_text())["id"]: p for p in sorted(built.glob("*.json"))}
    existing = {w["name"]: w["id"] for w in api.list("/workflows")}
    ids = {}
    # Make sure each workflow exists first, to learn its ID (workflows refer to each other).
    for build_id, path in files.items():
        name = json.loads(path.read_text())["name"]
        if name not in existing:
            empty = {"name": name, "nodes": [], "connections": {}, "settings": {}}
            existing[name] = api.call("POST", "/workflows", empty)["id"]
        ids[build_id] = existing[name]
    mapping = {**ids, **cred_ids}
    # n8n refuses a workflow whose error workflow is unpublished, and publishing a caller before
    # its sub-workflows: so the error handler goes first, then the sub-workflows, then the intakes.
    order = [WF[k] for k in ("error", "route", "send", "webform", "whatsapp", "gmail")]
    for build_id in sorted(files, key=lambda i: order.index(i) if i in order else len(order)):
        text = files[build_id].read_text()
        for old, new in mapping.items():
            text = text.replace(f'"{old}"', json.dumps(new))
        wf = json.loads(text)
        api.call("PUT", f"/workflows/{ids[build_id]}", {k: wf[k] for k in WORKFLOW_FIELDS})
        if build_id in publish:
            api.call("POST", f"/workflows/{ids[build_id]}/publish", {})
        print(f"  {wf['name']}: saved" + (" and published" if build_id in publish else ""))


def main() -> None:
    e = env()
    n8n_url = e.get("N8N_URL", "").rstrip("/")
    service_url = e.get("CALLBACK_BASE_URL", "").rstrip("/")
    for name, value in (("N8N_URL", n8n_url), ("CALLBACK_BASE_URL", service_url)):
        if not value.startswith("https://"):
            sys.exit(f"{name} in backend/.env must be the public https URL (got {value or 'nothing'})")
    if not e.get("N8N_API_KEY"):
        sys.exit("N8N_API_KEY is empty in backend/.env: create one in n8n > Settings > n8n API")

    creds, whatsapp = dev_credentials(e)
    api = N8n(n8n_url, e["N8N_API_KEY"])

    out = ROOT / ".build" / "n8n-remote"
    build = [
        sys.executable,
        str(ROOT / "n8n" / "build_workflows.py"),
        "--service-url",
        service_url,
        "--out",
        str(out),
    ]
    subprocess.run([*build, *build_args(e, whatsapp)], check=True, capture_output=True)

    print(f"Credentials on {n8n_url}:")
    cred_ids = sync_credentials(api, creds, gmail_credential(e))
    print("Workflows:")
    publish = ["error", "route", "send", "webform"] + (["whatsapp"] if whatsapp else [])
    sync_workflows(api, out, cred_ids, [WF[k] for k in publish])

    print(f"\nDone. n8n: {n8n_url}  ·  LeadFlow as n8n sees it: {service_url}")
    print(
        f"Gmail: add {n8n_url}/rest/oauth2-credential/callback as a redirect URI on the Google OAuth client, "
        'then in n8n open Credentials > "Gmail (shared inbox)" > Sign in with Google and publish "Intake: Gmail".'
    )


if __name__ == "__main__":
    main()
