"""Admin dashboard: sign-in, the seed account, and the overview endpoints."""

from src import cli
from src.accounts import hash_password, upsert_user, verify_password

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD, DASH, submit_form


def test_password_hashing():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$") and "correct" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong password!", stored)
    assert not verify_password("x", "garbage")


async def test_login_me_logout(client, anon):
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["email"] == ADMIN_EMAIL and me.json()["name"] == "sam"
    assert (await client.post("/api/auth/logout", headers=DASH)).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/drafts")).status_code == 401


async def test_wrong_password_and_unknown_email(app, database, anon):
    async with database.sessionmaker() as session:
        await upsert_user(session, ADMIN_EMAIL, ADMIN_PASSWORD)
    for email, password in ((ADMIN_EMAIL, "not the password"), ("nobody@x.example", ADMIN_PASSWORD)):
        r = await anon.post("/api/auth/login", json={"email": email, "password": password}, headers=DASH)
        assert r.status_code == 401 and "intake_session" not in r.cookies
    # email is case-insensitive
    r = await anon.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL.upper(), "password": ADMIN_PASSWORD}, headers=DASH
    )
    assert r.status_code == 200


async def test_login_from_another_site_is_blocked(app, database, anon):
    async with database.sessionmaker() as session:
        await upsert_user(session, ADMIN_EMAIL, ADMIN_PASSWORD)
    r = await anon.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403


async def test_password_reset_signs_out_everywhere(client, database):
    async with database.sessionmaker() as session:
        await upsert_user(session, ADMIN_EMAIL, "a brand new password")
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_seed_admin_creates_once(settings, database, monkeypatch, capsys):
    settings.admin_seed_email = "Owner@Agency.example"
    settings.admin_seed_password = type(settings.admin_seed_password)("seed password 123")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert await cli._seed_admin() == 0
    assert "created owner@agency.example" in capsys.readouterr().out
    settings.admin_seed_password = type(settings.admin_seed_password)("another password 456")
    assert await cli._seed_admin() == 0
    assert "already exists" in capsys.readouterr().out
    # The first password still works: the seed never overwrites an account.
    from src.accounts import authenticate

    async with database.sessionmaker() as session:
        assert await authenticate(session, "owner@agency.example", "seed password 123")


async def test_action_view_stats_and_search(client):
    await submit_form(client, email="dan@northwind.example", subject="Drivers", message="URGENT need drivers")
    await submit_form(client, email="acc@finch.example", message="Resend invoice 4471")  # low confidence
    await submit_form(client, email="seo@spam.example", message="Cheap SEO backlinks")

    action = (await client.get("/api/inquiries?view=action")).json()
    assert {i["contact_email"] for i in action} == {"dan@northwind.example", "acc@finch.example"}
    dan = next(i for i in action if i["contact_email"] == "dan@northwind.example")
    assert dan["draft"]["status"] == "pending" and dan["draft"]["subject"] == "Re: Drivers"

    assert len((await client.get("/api/inquiries")).json()) == 3
    [hit] = (await client.get("/api/inquiries?q=northwind")).json()
    assert hit["contact_email"] == "dan@northwind.example"

    stats = (await client.get("/api/stats")).json()
    assert stats["drafts_waiting"] == 1 and stats["to_review"] == 1
    assert stats["today_total"] == 3 and stats["today_spam"] == 1 and stats["today_urgent"] == 1


async def test_resolve_returns_inquiry_with_new_draft(client):
    [plan] = (await submit_form(client, email="acc@finch.example", message="Resend invoice 4471")).json()[
        "items"
    ]
    r = await client.post(
        f"/api/inquiries/{plan['inquiry_id']}/resolve-review", json={"type": "employer"}, headers=DASH
    )
    assert r.status_code == 200 and r.json()["draft"]["status"] == "pending"
