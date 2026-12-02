"""Command-line helpers.

recruit-intake try-classifier tests/fixtures/inquiries.json
    Run sample messages through the real Gemini classifier (no database, no HubSpot)
    and compare against the expected labels. Use it when tuning the prompt.

recruit-intake seed-admin
    Create the admin dashboard account from ADMIN_SEED_EMAIL / ADMIN_SEED_PASSWORD if it doesn't
    exist yet. Runs on every container start; never changes an existing account.

recruit-intake create-admin --email sam@agency.example --name Sam
    Add a dashboard user, or reset an existing user's password. Prompts for the password.
"""

import argparse
import asyncio
import getpass
import json
import sys
from pathlib import Path

from sqlalchemy import select

from .accounts import MIN_PASSWORD_LENGTH, upsert_user
from .classifier import GeminiClassifier
from .config import get_settings
from .db import Database
from .models import AdminUser
from .schemas import NormalizedInquiry


def _norm(v: object) -> object:
    return v.strip().lower() if isinstance(v, str) else v


async def _try_classifier(cases: list[dict]) -> int:
    s = get_settings()
    classifier = GeminiClassifier(s.gemini_api_key.get_secret_value(), s.gemini_model)
    mismatches = 0
    try:
        for case in cases:
            inquiry = NormalizedInquiry.model_validate(case["inquiry"])
            result = await classifier.classify(inquiry)
            c = result.classification
            expect = case.get("expect", {})
            wrong = [k for k, v in expect.items() if _norm(getattr(c, k)) != _norm(v)]
            mismatches += bool(wrong)
            mark = "MISMATCH " + ",".join(wrong) if wrong else "ok"
            print(f"[{mark}] {case['name']}: {c.type} / {c.urgency} ({c.confidence:.2f}) - {c.reasoning}")
            if c.draft_reply:
                print("    draft: " + c.draft_reply.replace("\n", "\n           ")[:600])
    finally:
        await classifier.close()
    print(f"\n{len(cases) - mismatches}/{len(cases)} matched expectations")
    return 1 if mismatches else 0


async def _seed_admin() -> int:
    s = get_settings()
    email, password = s.admin_seed_email.strip().lower(), s.admin_seed_password.get_secret_value()
    if not (email and password):
        print("seed-admin: ADMIN_SEED_EMAIL/ADMIN_SEED_PASSWORD not set, skipping")
        return 0
    db = Database(s.database_url)
    try:
        async with db.sessionmaker() as session:
            if await session.scalar(select(AdminUser).where(AdminUser.email == email)):
                print(f"seed-admin: {email} already exists, leaving it as is")
                return 0
            await upsert_user(session, email, password, s.admin_seed_name)
            print(f"seed-admin: created {email}")
    except ValueError as exc:
        print(f"seed-admin: {exc}", file=sys.stderr)
        return 1
    finally:
        await db.dispose()
    return 0


async def _create_admin(email: str, name: str | None) -> int:
    password = getpass.getpass(f"Password for {email} (min {MIN_PASSWORD_LENGTH} characters): ")
    if password != getpass.getpass("Repeat: "):
        print("Passwords don't match", file=sys.stderr)
        return 1
    db = Database(get_settings().database_url)
    try:
        async with db.sessionmaker() as session:
            user, created = await upsert_user(session, email, password, name)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        await db.dispose()
    print(f"{'Created' if created else 'Updated (password reset, signed out everywhere)'}: {user.email}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="recruit-intake")
    sub = parser.add_subparsers(dest="cmd", required=True)
    tc = sub.add_parser("try-classifier", help="Run fixture messages through Gemini")
    tc.add_argument("fixtures", type=Path)
    sub.add_parser("seed-admin", help="Create the ADMIN_SEED_EMAIL dashboard account if missing")
    ca = sub.add_parser("create-admin", help="Add a dashboard user or reset their password")
    ca.add_argument("--email", required=True)
    ca.add_argument("--name")
    args = parser.parse_args()
    if args.cmd == "try-classifier":
        sys.exit(asyncio.run(_try_classifier(json.loads(args.fixtures.read_text()))))
    if args.cmd == "seed-admin":
        sys.exit(asyncio.run(_seed_admin()))
    if args.cmd == "create-admin":
        sys.exit(asyncio.run(_create_admin(args.email, args.name)))
