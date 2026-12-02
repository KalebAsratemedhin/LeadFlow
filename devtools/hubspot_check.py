#!/usr/bin/env python3
"""Check a real HubSpot account before pointing the workflows at it.

    uv run python devtools/hubspot_check.py           # read-only: key, scopes, pipelines
    uv run python devtools/hubspot_check.py --write    # also create, find and delete test records

Uses HUBSPOT_SERVICE_KEY from .env and never prints it. The read-only part lists the
deal pipelines and stages, so you can copy the IDs into HUBSPOT_PIPELINE_ID and
HUBSPOT_DEAL_STAGE_ID. --write does what "Route inquiry" does (contact, company, deal and note
with the same association type IDs, the v3 contact-to-company link, the deal search filtered
by associated contact), then archives everything it created.
"""

import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from src.routing import ASSOC  # noqa: E402

BASE = "https://api.hubapi.com"
failures = 0


def env() -> dict[str, str]:
    values = {}
    for line in (ROOT / "backend" / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


def report(ok: bool, label: str, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"  {'OK  ' if ok else 'FAIL'} {label}" + (f": {detail}" if detail else ""))


def error_text(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    msg = body.get("message", "")
    # Missing-scope errors name the scopes that are needed
    for err in body.get("errors") or []:
        if ctx := err.get("context", {}).get("requiredGranularScopes"):
            msg += f" (needs: {', '.join(ctx)})"
    return f"HTTP {resp.status_code} {msg}".strip()


def assoc(to_id: str, type_id: int) -> dict:
    return {
        "to": {"id": to_id},
        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}],
    }


def read_checks(hs: httpx.Client, e: dict[str, str]) -> None:
    print("Account")
    r = hs.get("/account-info/v3/details")
    if r.is_success:
        d = r.json()
        portal = str(d.get("portalId"))
        report(True, "service key accepted", f"portal {portal}, {d.get('accountType')}, {d.get('timeZone')}")
        if e.get("HUBSPOT_PORTAL_ID") and e["HUBSPOT_PORTAL_ID"] != portal:
            report(False, "HUBSPOT_PORTAL_ID in .env", f"is {e['HUBSPOT_PORTAL_ID']}, account is {portal}")
    else:
        report(r.status_code != 401, "account details", error_text(r))
        if r.status_code == 401:
            sys.exit("The service key was rejected. Check HUBSPOT_SERVICE_KEY in .env.")

    print("Read access (search)")
    for obj in ("contacts", "companies", "deals", "notes"):
        r = hs.post(f"/crm/v3/objects/{obj}/search", json={"limit": 1})
        report(r.is_success, obj, "" if r.is_success else error_text(r))

    print("Deal pipelines")
    r = hs.get("/crm/v3/pipelines/deals")
    if not r.is_success:
        report(False, "list pipelines", error_text(r))
        return
    want_p, want_s = (
        e.get("HUBSPOT_PIPELINE_ID") or "default",
        e.get("HUBSPOT_DEAL_STAGE_ID") or "appointmentscheduled",
    )
    found_p = found_s = False
    for p in r.json()["results"]:
        print(f"    pipeline {p['id']!r}  ({p['label']})")
        for s in sorted(p["stages"], key=lambda s: s["displayOrder"]):
            closed = " [closed]" if s.get("metadata", {}).get("isClosed") == "true" else ""
            print(f"      stage {s['id']!r}  ({s['label']}){closed}")
            if p["id"] == want_p and s["id"] == want_s:
                found_s = True
        found_p |= p["id"] == want_p
    report(found_p, f"pipeline {want_p!r} exists")
    report(found_s, f"stage {want_s!r} is in that pipeline")

    if prop := e.get("HUBSPOT_CONTACT_TYPE_PROPERTY"):
        r = hs.get(f"/crm/v3/properties/contacts/{prop}")
        report(r.is_success, f"contact property {prop!r}", "" if r.is_success else error_text(r))


def write_checks(hs: httpx.Client, e: dict[str, str]) -> None:
    print("Write test (records are archived at the end)")
    tag = uuid.uuid4().hex[:8]
    created: list[tuple[str, str]] = []

    def create(obj: str, body: dict) -> str | None:
        r = hs.post(f"/crm/v3/objects/{obj}", json=body)
        report(
            r.is_success,
            f"create {obj[:-1] if obj != 'companies' else 'company'}",
            "" if r.is_success else error_text(r),
        )
        if r.is_success:
            created.append((obj, r.json()["id"]))
            return r.json()["id"]
        return None

    try:
        contact = create(
            "contacts",
            {
                "properties": {
                    "email": f"hubspot-check-{tag}@example.com",
                    "firstname": "Check",
                    "lastname": tag,
                }
            },
        )
        company = create(
            "companies", {"properties": {"name": f"HubSpot check {tag}", "domain": f"check-{tag}.example"}}
        )
        if not (contact and company):
            return
        # The workflow's path for an existing company: v3 link, contact -> company (279)
        r = hs.put(
            f"/crm/v3/objects/contacts/{contact}/associations/companies/{company}/{ASSOC['contact_to_company']}"
        )
        report(r.is_success, "link contact to company (v3, 279)", "" if r.is_success else error_text(r))
        pipeline = e.get("HUBSPOT_PIPELINE_ID") or "default"
        deal = create(
            "deals",
            {
                "properties": {
                    "dealname": f"HubSpot check {tag}",
                    "pipeline": pipeline,
                    "dealstage": e.get("HUBSPOT_DEAL_STAGE_ID") or "appointmentscheduled",
                },
                "associations": [
                    assoc(contact, ASSOC["deal_to_contact"]),
                    assoc(company, ASSOC["deal_to_company"]),
                ],
            },
        )
        if not deal:
            return
        note = create(
            "notes",
            {
                "properties": {
                    "hs_note_body": f"<p>HubSpot check {tag}</p>",
                    "hs_timestamp": str(int(time.time() * 1000)),
                },
                "associations": [
                    assoc(contact, ASSOC["note_to_contact"]),
                    assoc(company, ASSOC["note_to_company"]),
                    assoc(deal, ASSOC["note_to_deal"]),
                ],
            },
        )

        # The workflow's deal reuse: open deal in the pipeline associated with the contact.
        # Search is eventually consistent, so new records can take a few seconds to show up.
        search = {
            "filterGroups": [
                {
                    "filters": [
                        {"propertyName": "associations.contact", "operator": "EQ", "value": contact},
                        {"propertyName": "pipeline", "operator": "EQ", "value": pipeline},
                        {"propertyName": "hs_is_closed", "operator": "EQ", "value": "false"},
                    ]
                }
            ],
            "limit": 1,
        }
        start, hit = time.time(), None
        while time.time() - start < 30 and not hit:
            r = hs.post("/crm/v3/objects/deals/search", json=search)
            if not r.is_success:
                report(False, "deal search by associated contact", error_text(r))
                break
            hit = next((d for d in r.json()["results"] if d["id"] == deal), None)
            if not hit:
                time.sleep(2)
        if hit:
            report(True, "deal search by associated contact finds it", f"after {time.time() - start:.0f}s")
        elif r.is_success:
            report(False, "deal search by associated contact", "not found within 30s")

        r = hs.get(f"/crm/v4/objects/contacts/{contact}/associations/companies")
        linked = r.is_success and any(str(x["toObjectId"]) == company for x in r.json()["results"])
        report(linked, "contact is associated with the company")
        if note:
            r = hs.get(f"/crm/v3/objects/notes/{note}", params={"associations": "contacts,companies,deals"})
            got = r.json().get("associations", {}) if r.is_success else {}
            report(
                all(k in got for k in ("contacts", "companies", "deals")),
                "note is on contact, company and deal",
            )
    finally:
        for obj, obj_id in reversed(created):
            r = hs.delete(f"/crm/v3/objects/{obj}/{obj_id}")
            if not r.is_success:
                print(f"  WARN could not archive {obj} {obj_id}: {error_text(r)}")
        if created:
            print(f"  archived {len(created)} test records")


def main() -> None:
    e = env()
    key = e.get("HUBSPOT_SERVICE_KEY")
    if not key:
        sys.exit("HUBSPOT_SERVICE_KEY is empty in .env")
    with httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {key}"}, timeout=30) as hs:
        read_checks(hs, e)
        if "--write" in sys.argv:
            write_checks(hs, e)
    print("\nAll checks passed." if not failures else f"\n{failures} check(s) failed.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
