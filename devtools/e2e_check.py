#!/usr/bin/env python3
"""End-to-end check of the n8n workflows + intake service on the local dev stack.

    docker compose --profile dev up -d --build
    python devtools/n8n_dev_setup.py
    uv run python devtools/e2e_check.py

Requires AI_PROVIDER=stub (deterministic classification) and HUBSPOT_API_BASE=http://hubspot-mock:8000.
Sends messages through n8n's real webhook and checks HubSpot (mock) and the intake DB.

    --gmail-to you@gmail.com   step 7 sends a real reply from the connected Gmail account to this
                               address (needs the Gmail credential signed in). Without it, step 7
                               checks that an unconnected Gmail fails cleanly and stays retryable.
"""

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ENV = dict(
    line.split("=", 1)
    for line in (ROOT / ".env").read_text().splitlines()
    if "=" in line and not line.lstrip().startswith("#")
)
N8N = "http://localhost:5678"
SVC = "http://localhost:8000"
HUBSPOT = "http://localhost:8090"
AUTH = ("e2e", ENV["ADMIN_TOKEN"])
RUN = str(int(time.time()))  # makes every run's messages new, so the script can be re-run
DAN = f"dan.{RUN}@northwind.example"
PRIYA = f"priya.{RUN}@gmail.com"
KEVIN = f"kevin.{RUN}@rankboost.example"
ACCOUNTS = f"accounts.{RUN}@finch.example"
failures = 0


def check(label: str, ok: bool, detail: object = "") -> None:
    global failures
    failures += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail and not ok else ""))


def wait_for(fn: Callable[[], object], timeout: float = 30) -> object:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if result := fn():
            return result
        time.sleep(1)
    return None


def form(secret: str | None = None, **fields: str) -> httpx.Response:
    return httpx.post(
        f"{N8N}/webhook/inquiry/webform", params={"secret": secret or ENV["WEBFORM_SECRET"]}, json=fields
    )


def hubspot() -> dict:
    return httpx.get(f"{HUBSPOT}/_state").json()


def count(obj: str) -> int:
    return len(hubspot()["objects"].get(obj, []))


def inquiries() -> list[dict]:
    return httpx.get(f"{SVC}/api/inquiries", auth=AUTH).json()


def inquiry_by_email(email: str, body_contains: str = "") -> dict | None:
    return next((i for i in inquiries() if i["contact_email"] == email and body_contains in i["body"]), None)


def failed_runs() -> list[dict]:
    return httpx.get(f"{SVC}/api/failed-runs", auth=AUTH).json()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gmail-to", help="send step 7's reply for real, to this address")
    args = ap.parse_args()
    httpx.post(f"{HUBSPOT}/_reset")
    base_failures = len(failed_runs())

    print("1. Urgent employer via web form")
    r = form(name="Dan Okafor", email=DAN, company="Northwind Logistics",
             message="We urgently need 2 forklift drivers for nights, starting Monday.")  # fmt: skip
    check("n8n accepted the webhook", r.status_code == 200, r.text)
    row = wait_for(lambda: (i := inquiry_by_email(DAN)) and i["status"] == "routed" and i)
    check(
        "classified as urgent employer and routed",
        bool(row) and (row["inquiry_type"], row["urgency"]) == ("employer", "high"),
        row,
    )
    state = hubspot()["objects"]
    check("HubSpot: 1 contact, 1 company, 1 deal, 1 note",
          [len(state.get(k, [])) for k in ("contacts", "companies", "deals", "notes")] == [1, 1, 1, 1], state.keys())  # fmt: skip
    check(
        "deal name uses the company",
        state["deals"][0]["properties"]["dealname"].startswith("Northwind Logistics"),
    )
    check(
        "HubSpot IDs reported back to the service",
        bool(row) and all(row[k] for k in ("hubspot_contact_id", "hubspot_company_id", "hubspot_deal_id")),
    )
    slack_fail = wait_for(
        lambda: [
            f
            for f in failed_runs()[: len(failed_runs()) - base_failures]
            if f["step"] == "Alert sales on Slack"
        ]
    )
    check("Slack alert attempted (dev token fails -> logged by error workflow)", bool(slack_fail))

    print("2. Same submission again (double-click / redelivery)")
    before = len(hubspot()["requests"])
    form(name="Dan Okafor", email=DAN, company="Northwind Logistics",
         message="We urgently need 2 forklift drivers for nights, starting Monday.")  # fmt: skip
    time.sleep(4)
    check("no HubSpot calls for the duplicate", len(hubspot()["requests"]) == before)

    print("3. Follow-up from the same employer")
    form(
        email=DAN.upper(),
        message="Following up on the forklift drivers - any update? Also need 1 supervisor.",
    )
    wait_for(lambda: count("notes") == 2)
    check("still 1 contact, 1 company, 1 deal; note added",
          [count(k) for k in ("contacts", "companies", "deals", "notes")] == [1, 1, 1, 2])  # fmt: skip

    print("4. Candidate")
    form(
        name="Priya Shah",
        email=PRIYA,
        message="Hi, CV attached - looking for warehouse work in Leeds.",
    )
    row = wait_for(lambda: (i := inquiry_by_email(PRIYA)) and i["status"] == "routed" and i)
    check("candidate routed", bool(row) and row["inquiry_type"] == "candidate", row)
    check("contact created, no company or deal for a gmail candidate",
          [count(k) for k in ("contacts", "companies", "deals")] == [2, 1, 1])  # fmt: skip

    print("5. Spam")
    before = len(hubspot()["requests"])
    form(email=KEVIN, message="We guarantee first-page SEO rankings in 30 days!")
    row = wait_for(lambda: inquiry_by_email(KEVIN))
    time.sleep(3)
    check(
        "marked spam, nothing sent to HubSpot",
        bool(row) and row["inquiry_type"] == "spam" and len(hubspot()["requests"]) == before,
        row,
    )

    print("6. Low confidence -> human review -> routed via n8n webhook")
    form(
        name="Accounts",
        email=ACCOUNTS,
        message="Could you resend invoice 4471? The PDF did not arrive.",
    )
    row = wait_for(lambda: (i := inquiry_by_email(ACCOUNTS)) and i)
    check("held for review", bool(row) and row["status"] == "review", row)
    contacts_before = count("contacts")
    if row:
        resp = httpx.post(
            f"{SVC}/api/inquiries/{row['id']}/resolve-review", json={"type": "employer"}, auth=AUTH
        )
        check("review resolved", resp.status_code == 200, resp.text)
        routed = wait_for(lambda: (i := inquiry_by_email(ACCOUNTS)) and i["status"] == "routed" and i)
        check(
            "routed to HubSpot after review",
            bool(routed) and count("contacts") == contacts_before + 1,
            routed,
        )

    print("7. Approve a draft -> n8n 'Send reply' -> Gmail")
    to = args.gmail_to or f"lead.{RUN}@example.com"
    form(
        name="Test Lead", email=to, subject=f"Staffing {RUN}", message="We need 3 warehouse staff next month."
    )
    draft = wait_for(
        lambda: next(
            (d for d in httpx.get(f"{SVC}/api/drafts", auth=AUTH).json() if d["to_address"] == to.lower()),
            None,
        )
    )
    check("draft waiting for approval", bool(draft))
    if draft:
        httpx.patch(f"{SVC}/api/drafts/{draft['id']}", json={"body": f"e2e test reply {RUN}"}, auth=AUTH)
        resp = httpx.post(f"{SVC}/api/drafts/{draft['id']}/approve", auth=AUTH, timeout=90)
        if args.gmail_to:
            check("sent from Gmail", resp.status_code == 200 and resp.json()["status"] == "sent", resp.text)
            print(f"  -> check {to} for subject 'Re: Staffing {RUN}'")
        else:
            d = next(
                d
                for d in httpx.get(f"{SVC}/api/drafts?status=send_failed", auth=AUTH).json()
                if d["id"] == draft["id"]
            )
            check("Gmail not connected: send fails cleanly, draft stays retryable",
                  resp.status_code == 502 and d["status"] == "send_failed", resp.text)  # fmt: skip

    print("8. Bad form secret")
    resp = form(secret="wrong", email=f"x.{RUN}@y.example", message="test")
    failed = wait_for(
        lambda: any(f["step"] == "Classify (intake service)" for f in failed_runs()), timeout=45
    )
    check("rejected by the service and logged as a failed n8n run", bool(failed))

    print(f"\n{'All checks passed' if not failures else f'{failures} check(s) failed'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
