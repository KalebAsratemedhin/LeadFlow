#!/usr/bin/env python3
"""Load the workflows and dev credentials into the local docker-compose n8n, and publish them.

    docker compose --profile dev up -d --build
    python devtools/n8n_dev_setup.py

Dev credentials point at the HubSpot mock and a dummy Slack token (Slack calls fail, which
exercises the error workflow). Gmail: the OAuth client from GOOGLE_CLIENT_ID/SECRET is imported
once; you then click "Sign in with Google" on the credential in n8n and publish "Intake: Gmail"
(see README). Re-running this script never overwrites a connected Gmail credential.
WhatsApp is set up from .env when its values are present.
"""

import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "n8n"))
from build_workflows import CRED, WF  # noqa: E402


def env() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


def sh(*args: str) -> None:
    print("+", " ".join(args))
    subprocess.run(args, check=True, cwd=ROOT)


def ensure_n8n_running() -> None:
    """Start n8n if needed and wait until it answers (first start runs migrations: minutes)."""
    sh("docker", "compose", "up", "-d", "n8n")
    deadline = time.time() + 600
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://localhost:5678/healthz/readiness", timeout=5) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(3)
    sys.exit("n8n did not become ready within 10 minutes; check `docker compose logs n8n`")


def gmail_credential_state(cred_id: str) -> str:
    """'missing', 'connected' (signed in to Google: has a token) or 'not_connected'."""
    exec_ = ["docker", "compose", "exec", "-T", "n8n"]
    result = subprocess.run(
        [
            *exec_,
            "n8n",
            "export:credentials",
            f"--id={cred_id}",
            "--decrypted",
            "--output=/tmp/gmail-cred.json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    if "No credentials found" in output:
        return "missing"
    if result.returncode != 0:
        sys.exit(f"Could not check the Gmail credential in n8n:\n{output}")
    try:
        data = subprocess.run(
            [*exec_, "cat", "/tmp/gmail-cred.json"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout
    finally:  # the export holds decrypted secrets
        subprocess.run([*exec_, "rm", "-f", "/tmp/gmail-cred.json"], cwd=ROOT, capture_output=True)
    [cred] = json.loads(data)
    return "connected" if (cred.get("data") or {}).get("oauthTokenData") else "not_connected"


def credential(key: str, data: dict) -> dict:
    [(ctype, ref)] = CRED[key].items()
    return {"id": ref["id"], "name": ref["name"], "type": ctype, "data": data}


def main() -> None:
    e = env()
    for required in ("SERVICE_API_KEY", "N8N_WEBHOOK_SECRET"):
        if not e.get(required):
            sys.exit(f"{required} is empty in .env")

    ensure_n8n_running()
    creds = [
        credential("service", {"name": "X-API-Key", "value": e["SERVICE_API_KEY"]}),
        credential("callback", {"name": "X-Intake-Secret", "value": e["N8N_WEBHOOK_SECRET"]}),
        credential("hubspot", {"appToken": "dev-token"}),
        credential("slack", {"accessToken": "xoxb-dev-not-a-real-token"}),
    ]
    # Gmail: never overwrite a credential that is signed in to Google (it holds the token).
    # A missing, placeholder or not-yet-connected one gets the OAuth client from .env.
    gmail_state = gmail_credential_state(CRED["gmail"]["gmailOAuth2"]["id"])
    if gmail_state == "connected":
        print("Gmail credential is signed in to Google: leaving it as is")
    else:
        client_id, client_secret = e.get("GOOGLE_CLIENT_ID"), e.get("GOOGLE_CLIENT_SECRET")
        if not (client_id and client_secret):
            print("GOOGLE_CLIENT_ID/SECRET not set: importing a placeholder Gmail credential")
        creds.append(
            credential(
                "gmail",
                {"clientId": client_id or "placeholder", "clientSecret": client_secret or "placeholder"},
            )
        )
    # Real WhatsApp test account if configured in .env, otherwise a placeholder
    # ("Send reply" cannot be published unless its WhatsApp credential exists).
    whatsapp = all(
        e.get(k)
        for k in (
            "WHATSAPP_ACCESS_TOKEN",
            "WHATSAPP_BUSINESS_ACCOUNT_ID",
            "WHATSAPP_PHONE_NUMBER_ID",
            "META_APP_ID",
            "META_APP_SECRET",
        )
    )
    if whatsapp:
        creds += [
            credential(
                "whatsapp",
                {
                    "accessToken": e["WHATSAPP_ACCESS_TOKEN"],
                    "businessAccountId": e["WHATSAPP_BUSINESS_ACCOUNT_ID"],
                },
            ),
            credential(
                "whatsapp_trigger", {"clientId": e["META_APP_ID"], "clientSecret": e["META_APP_SECRET"]}
            ),
        ]
    else:
        creds.append(
            credential("whatsapp", {"accessToken": "dev-not-a-real-token", "businessAccountId": "0"})
        )
    # Build into a gitignored folder: dev builds carry personal values (e.g. your WhatsApp
    # phone number ID) that must not end up in the committed n8n/workflows/ defaults.
    out = ROOT / ".build" / "n8n-workflows"
    build = [
        sys.executable,
        "n8n/build_workflows.py",
        "--service-url",
        "http://intake:8000",
        "--out",
        str(out),
    ]
    if whatsapp:
        build += ["--whatsapp-phone-number-id", e["WHATSAPP_PHONE_NUMBER_ID"]]
    sh(*build)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "credentials.json"
        path.write_text(json.dumps(creds))
        sh("docker", "compose", "cp", str(path), "n8n:/tmp/credentials.json")
    sh("docker", "compose", "cp", f"{out}/.", "n8n:/tmp/workflows/")
    sh("docker", "compose", "exec", "-T", "n8n", "n8n", "import:credentials", "--input=/tmp/credentials.json")
    sh("docker", "compose", "exec", "-T", "-u", "root", "n8n", "rm", "-f", "/tmp/credentials.json")
    sh(
        "docker",
        "compose",
        "exec",
        "-T",
        "n8n",
        "n8n",
        "import:workflow",
        "--separate",
        "--input=/tmp/workflows",
    )
    # Sub-workflows and the error workflow first: n8n refuses to publish a caller before them.
    keys = ["error", "route", "send", "webform"] + (["whatsapp"] if whatsapp else [])
    for key in keys:
        sh("docker", "compose", "exec", "-T", "n8n", "n8n", "publish:workflow", f"--id={WF[key]}")
    sh("docker", "compose", "restart", "n8n")
    if whatsapp:
        print("\nWhatsApp intake published: n8n registers its webhook with your Meta app on startup.")
        print("Check: Meta app > WhatsApp > Configuration shows the callback URL.")
    print(
        "\nDone. n8n: http://localhost:5678  ·  review: http://localhost:8000/review  ·  HubSpot mock: http://localhost:8090/_state"
    )
    print(
        'Gmail: open Credentials > "Gmail (shared inbox)" > Sign in with Google, then publish "Intake: Gmail".'
    )


if __name__ == "__main__":
    main()
