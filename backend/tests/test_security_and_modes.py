from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import resolve_runtime_mode, validate_runtime_configuration
from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.services import auth_service, secrets_service


@pytest.fixture()
def hosted_client(tmp_path: Path):
    db_file = tmp_path / "hosted_sec.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    vault_file = tmp_path / "test_vault.dpapi.json"
    secrets_service.set_vault_path_for_tests(vault_file)
    auth_service.clear_rate_limits_for_tests()

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    with patch.dict(
        os.environ,
        {
            "STACKFORGE_RUNTIME_MODE": "HOSTED_FREE",
            "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1",
        },
        clear=False,
    ):
        with TestClient(app) as client:
            yield client, TestSession

    app.dependency_overrides.clear()
    secrets_service.set_vault_path_for_tests(None)
    auth_service.clear_rate_limits_for_tests()
    engine.dispose()


def test_hosted_free_requires_postgresql_unless_explicitly_bypassed():
    with patch.dict(
        os.environ,
        {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "DATABASE_URL": "sqlite:///./stackforge.db"},
        clear=False,
    ):
        os.environ.pop("STACKFORGE_ALLOW_EPHEMERAL_SQLITE", None)
        assert resolve_runtime_mode() == "HOSTED_FREE"
        with pytest.raises(RuntimeError, match="persistent external PostgreSQL"):
            validate_runtime_configuration("sqlite:///./stackforge.db")
        # PostgreSQL URI passes cleanly
        validate_runtime_configuration("postgresql://user:pass@localhost:5432/stackforge")


def test_p0_rbac_unauthenticated_member_admin_and_csrf_and_secrets(hosted_client):
    client, _ = hosted_client

    # 1. Public health + auth/me remain accessible cleanly
    h = client.get("/api/health")
    assert h.status_code == 200
    h_json = h.json()
    assert h_json["runtime_mode"] == "HOSTED_FREE"
    assert h_json["auth_required"] is True
    assert h_json["refresh_strategy"] == "request_driven_ttl"
    assert h_json["scheduler_detail"]["disabled_reason"] == "disabled_in_hosted_free"

    me_unauth = client.get("/api/auth/me")
    assert me_unauth.status_code == 200
    assert me_unauth.json()["authenticated"] is False
    assert me_unauth.json()["require_auth"] is True
    assert me_unauth.json()["bootstrap_needed"] is True

    # 2. Unauthenticated reads of private community data & ALL mutations return 401
    unauth_checks = [
        ("GET", "/api/players", None),
        ("GET", "/api/players/rankings", None),
        ("GET", "/api/rooms", None),
        ("GET", "/api/standings/community", None),
        ("GET", "/api/trust/overview", None),
        ("GET", "/api/ops/overview", None),
        ("GET", "/api/settings/credentials", None),
        ("GET", "/api/imports/history", None),
        ("GET", "/api/auth/users", None),
        ("POST", "/api/players", {"display_name": "Anon"}),
        ("POST", "/api/players/refresh-all", None),
        ("POST", "/api/rooms", {"title": "AnonRoom"}),
        ("PUT", "/api/settings/credentials/steam", {"api_key": "1234567890"}),
        ("POST", "/api/trust/reports", {"community_player_id": "x", "summary": "bad"}),
    ]
    for method, path, body in unauth_checks:
        r = client.request(method, path, json=body)
        assert r.status_code == 401, f"Expected 401 for unauth {method} {path}, got {r.status_code}"

    # 3. First signup becomes OWNER; second signup becomes MEMBER
    r_owner = client.post(
        "/api/auth/signup",
        json={"email": "owner@stackforge.gg", "username": "OwnerOne", "password": "OwnerPassword123"},
    )
    assert r_owner.status_code == 200
    owner_tok = r_owner.json()["token"]
    assert r_owner.json()["user"]["role"] == "OWNER"
    owner_hdr = {"Authorization": f"Bearer {owner_tok}"}

    r_member = client.post(
        "/api/auth/signup",
        json={"email": "member@stackforge.gg", "username": "MemberOne", "password": "MemberPassword123"},
    )
    assert r_member.status_code == 200
    member_tok = r_member.json()["token"]
    member_id = r_member.json()["user"]["id"]
    assert r_member.json()["user"]["role"] == "MEMBER"
    member_hdr = {"Authorization": f"Bearer {member_tok}"}

    # Owner creates a real match room + 10 players + generates + finalizes lineup
    r_seed = client.post("/api/players/seed-demo", headers=owner_hdr)
    assert r_seed.status_code == 200
    players = client.get("/api/players", headers=owner_hdr).json()
    assert len(players) == 10
    room = client.post("/api/rooms", json={"title": "P0 Sec Cup"}, headers=owner_hdr).json()
    client.put(
        f"/api/rooms/{room['id']}/roster",
        json={"community_player_ids": [p["id"] for p in players]},
        headers=owner_hdr,
    )
    gen = client.post(f"/api/rooms/{room['id']}/generate", json={"seed": 7}, headers=owner_hdr).json()
    prop_id = gen["proposals"][0]["id"]
    fin = client.post(
        f"/api/rooms/{room['id']}/finalize",
        json={"generation_id": prop_id, "finalized_by": "OwnerOne"},
        headers=owner_hdr,
    )
    assert fin.status_code == 200
    share_slug = fin.json()["finalized_lineup"]["share_slug"]

    # Public share link remains accessible without auth and leaks zero emails/secrets
    pub_share = client.get(f"/api/lineups/{share_slug}")
    assert pub_share.status_code == 200
    assert "owner@stackforge.gg" not in pub_share.text

    # 4. MEMBER can read community roster/rooms/standings, submit feedback, and preview swaps
    assert client.get("/api/players", headers=member_hdr).status_code == 200
    assert client.get(f"/api/players/{players[0]['id']}/profile", headers=member_hdr).status_code == 200
    assert client.get("/api/rooms", headers=member_hdr).status_code == 200
    assert client.get("/api/standings/community", headers=member_hdr).status_code == 200
    assert (
        client.post(
            f"/api/rooms/{room['id']}/proposals/{prop_id}/feedback",
            json={
                "community_player_id": players[0]["id"],
                "feedback_type": "SWAP_REQUEST",
                "reason": "Swap check",
            },
            headers=member_hdr,
        ).status_code
        == 200
    )

    # 5. MEMBER gets 403 Forbidden on ALL admin/write endpoints
    member_forbidden = [
        ("POST", "/api/players", {"display_name": "Nope"}),
        ("PATCH", f"/api/players/{players[0]['id']}", {"display_name": "Hack"}),
        ("DELETE", f"/api/players/{players[0]['id']}", None),
        ("POST", f"/api/players/{players[0]['id']}/archive", None),
        ("POST", f"/api/players/{players[0]['id']}/refresh", None),
        ("POST", "/api/players/refresh-all", None),
        ("POST", "/api/players/seed-demo", None),
        ("POST", "/api/identity/resolve", {"query": "76561198000000001"}),
        ("GET", "/api/settings/credentials", None),
        ("PUT", "/api/settings/credentials/steam", {"api_key": "SECRET_STEAM_KEY_12345"}),
        ("DELETE", "/api/settings/credentials/steam", None),
        ("GET", "/api/ops/overview", None),
        ("GET", "/api/trust/overview", None),
        ("POST", "/api/trust/watchlist", {"community_player_id": players[0]["id"], "reason": "test"}),
        ("POST", "/api/rooms", {"title": "Blocked"}),
        ("POST", f"/api/rooms/{room['id']}/generate", {"seed": 1}),
        ("POST", f"/api/rooms/{room['id']}/finalize", {"generation_id": prop_id, "finalized_by": "MemberOne"}),
        ("POST", f"/api/rooms/{room['id']}/reopen", None),
        (
            "POST",
            f"/api/rooms/{room['id']}/result",
            {"map_played": "de_mirage", "team_a_score": 13, "team_b_score": 5},
        ),
        ("PATCH", f"/api/auth/users/{member_id}/role", {"role": "OWNER"}),
    ]
    for method, path, body in member_forbidden:
        r = client.request(method, path, json=body, headers=member_hdr)
        assert r.status_code == 403, f"Expected 403 for MEMBER {method} {path}, got {r.status_code}"

    # 6. Secret safety: save credential as OWNER and verify secret never appears in response
    raw_secret = "STEAM_SECRET_TEST_VALUE_9876"
    save_cred = client.put(
        "/api/settings/credentials/steam",
        json={"api_key": raw_secret, "validate_live": False},
        headers=owner_hdr,
    )
    assert save_cred.status_code == 200
    assert raw_secret not in save_cred.text
    list_cred = client.get("/api/settings/credentials", headers=owner_hdr)
    assert list_cred.status_code == 200
    assert raw_secret not in list_cred.text

    # 7. Owner role management: promote MEMBER -> ADMIN, and block demoting last OWNER
    promote = client.patch(f"/api/auth/users/{member_id}/role", json={"role": "ADMIN"}, headers=owner_hdr)
    assert promote.status_code == 200
    assert promote.json()["role"] == "ADMIN"
    # Now promoted ADMIN can create a room
    assert client.post("/api/rooms", json={"title": "Admin Room"}, headers=member_hdr).status_code == 201

    owner_id = r_owner.json()["user"]["id"]
    demote_last = client.patch(f"/api/auth/users/{owner_id}/role", json={"role": "MEMBER"}, headers=owner_hdr)
    assert demote_last.status_code == 409

    # 8. Cookie authentication requires matching X-CSRF-Token on unsafe methods
    with TestClient(app) as cookie_client:
        login_res = cookie_client.post(
            "/api/auth/login",
            json={"email": "owner@stackforge.gg", "password": "OwnerPassword123"},
        )
        assert login_res.status_code == 200
        csrf_tok = login_res.json()["csrf_token"]
        # Read succeeds via HttpOnly cookie
        assert cookie_client.get("/api/players").status_code == 200
        # Mutation without X-CSRF-Token is blocked with 403
        no_csrf = cookie_client.post("/api/rooms", json={"title": "CSRF Attack"})
        assert no_csrf.status_code == 403
        # Mutation with valid X-CSRF-Token succeeds
        with_csrf = cookie_client.post(
            "/api/rooms",
            json={"title": "CSRF Valid"},
            headers={"X-CSRF-Token": csrf_tok},
        )
        assert with_csrf.status_code == 201

    # 9. Login rate limiting blocks brute-force bursts with 429
    for idx in range(10):
        r_bad = client.post(
            "/api/auth/login",
            json={"email": "owner@stackforge.gg", "password": f"WrongPass{idx}"},
        )
        assert r_bad.status_code == 401
    r_limited = client.post(
        "/api/auth/login",
        json={"email": "owner@stackforge.gg", "password": "WrongPassFinal"},
    )
    assert r_limited.status_code == 429


@pytest.mark.anyio
async def test_local_scheduler_shutdown_and_startup_never_duplicates():
    import asyncio
    from app.services import scheduler

    await scheduler.stop_background_scheduler()
    with (
        patch.dict(os.environ, {"STACKFORGE_RUNTIME_MODE": "LOCAL"}, clear=False),
        patch.object(scheduler, "_scheduler_disabled", return_value=False),
    ):
        os.environ.pop("STACKFORGE_DISABLE_SCHEDULER", None)
        scheduler.start_background_scheduler()
        first_task = scheduler._scheduler_task
        assert first_task is not None and not first_task.done()
        # Calling start again while running must reuse the exact singleton task
        scheduler.start_background_scheduler()
        assert scheduler._scheduler_task is first_task
        sched_tasks = [t for t in asyncio.all_tasks() if t.get_name() == "stackforge-refresh-scheduler" and not t.done()]
        assert len(sched_tasks) == 1

        # Clean shutdown -> restart cycle yields a single fresh task cleanly
        await scheduler.stop_background_scheduler()
        assert scheduler._scheduler_task is None
        scheduler.start_background_scheduler()
        sched_tasks_after = [t for t in asyncio.all_tasks() if t.get_name() == "stackforge-refresh-scheduler" and not t.done()]
        assert len(sched_tasks_after) == 1
        await scheduler.stop_background_scheduler()
        assert scheduler._scheduler_task is None


def test_adversarial_concurrent_first_owner_expired_session_and_escalation(hosted_client):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.models import UserSession

    client, TestSession = hosted_client

    # 1. Concurrent first-owner signup race: only strictly 1 user can receive OWNER
    def _do_signup(idx: int):
        return client.post(
            "/api/auth/signup",
            json={
                "email": f"race{idx}@stackforge.gg",
                "username": f"RaceUser{idx}",
                "password": "RacePassword123",
            },
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        resps = list(pool.map(_do_signup, range(5)))

    assert all(r.status_code == 200 for r in resps)
    roles = [r.json()["user"]["role"] for r in resps]
    assert roles.count("OWNER") == 1
    assert roles.count("MEMBER") == 4

    owner_resp = next(r for r in resps if r.json()["user"]["role"] == "OWNER")
    member_resp = next(r for r in resps if r.json()["user"]["role"] == "MEMBER")
    owner_hdr = {"Authorization": f"Bearer {owner_resp.json()['token']}"}
    member_id = member_resp.json()["user"]["id"]
    member_hdr = {"Authorization": f"Bearer {member_resp.json()['token']}"}

    # 2. ADMIN cannot promote self or another user to OWNER (403)
    assert (
        client.patch(
            f"/api/auth/users/{member_id}/role",
            json={"role": "ADMIN"},
            headers=owner_hdr,
        ).status_code
        == 200
    )
    esc = client.patch(
        f"/api/auth/users/{member_id}/role",
        json={"role": "OWNER"},
        headers=member_hdr,
    )
    assert esc.status_code == 403

    # 3. Invalid & expired Bearer sessions return 401
    assert client.get("/api/players", headers={"Authorization": "Bearer completely_invalid_tok"}).status_code == 401
    assert client.get("/api/players", headers={"Authorization": "Bearer "}).status_code == 401

    with TestSession() as db:
        sess = db.scalars(select(UserSession)).first()
        assert sess is not None
        sess.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    # Wait until we test a token we just expired: check all expired tokens fail cleanly
    with TestSession() as db:
        for s in db.scalars(select(UserSession)).all():
            s.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.get("/api/players", headers=member_hdr).status_code == 401

    # 4. Cookie CSRF mismatch (wrong token) returns 403
    with TestClient(app) as c2:
        lr = c2.post(
            "/api/auth/login",
            json={"email": member_resp.json()["user"]["email"], "password": "RacePassword123"},
        )
        assert lr.status_code == 200
        wrong_csrf = c2.post(
            "/api/rooms",
            json={"title": "MismatchCSRF"},
            headers={"X-CSRF-Token": "forged-wrong-csrf-token"},
        )
        assert wrong_csrf.status_code == 403

        # 5. Logout revokes cookie session
        valid_csrf = lr.json()["csrf_token"]
        lo = c2.post("/api/auth/logout", headers={"X-CSRF-Token": valid_csrf})
        assert lo.status_code == 200
        assert c2.get("/api/players").status_code == 401

        # 6. Stale HttpOnly cookie is automatically cleared on /api/auth/me
        c2.cookies.set(auth_service.SESSION_COOKIE_NAME, "stale-dead-cookie")
        me_stale = c2.get("/api/auth/me")
        assert me_stale.status_code == 200
        assert me_stale.json()["authenticated"] is False
        assert "stackforge_session=" in me_stale.headers.get("set-cookie", "")
