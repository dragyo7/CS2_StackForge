from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.optimizer.engine import optimize_teams
from app.optimizer.normalizer import PlayerInput
from app.providers.external import FaceitProvider
from app.providers.steam import SteamProvider
from app.schemas import PlayerCreate
from app.services import player_service


def _setup_client(tmp_path: Path):
    db_file = tmp_path / "phase_b.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return engine, TestSession, TestClient(app)


@pytest.mark.anyio
async def test_b1_provider_retry_backoff_and_bulk_controlled_concurrency(tmp_path: Path):
    attempts = {"faceit": 0}

    def _faceit_retry_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/data/v4/players":
            attempts["faceit"] += 1
            if attempts["faceit"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0.1"}, json={"error": "slow down"})
            return httpx.Response(
                200,
                json={
                    "player_id": "fc-b1",
                    "nickname": "RetryAce",
                    "games": {"cs2": {"faceit_elo": 1850, "skill_level": 9}},
                },
            )
        if request.url.path == "/data/v4/players/fc-b1/stats/cs2":
            return httpx.Response(
                200,
                json={"lifetime": {"Matches": "40", "Win Rate %": "55", "Average K/D Ratio": "1.18", "ADR": "81.0"}},
            )
        return httpx.Response(404)

    fp = FaceitProvider(api_key="test-faceit", transport=httpx.MockTransport(_faceit_retry_handler))
    res = await fp.fetch_by_steam_id64("76561198000012345")
    assert res.status == "OK"
    assert res.data["faceit_elo"] == 1850
    assert attempts["faceit"] == 2

    def _steam_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={})

    sp = SteamProvider(api_key="test-steam", transport=httpx.MockTransport(_steam_429))
    sums = await sp.fetch_summaries(["76561198000012345"])
    assert sums["76561198000012345"].status == "RATE_LIMITED"
    assert sums["76561198000012345"].retry_eligible is True

    # Bulk refresh controlled concurrency with session_factory isolates failures cleanly
    db_file = tmp_path / "bulk_b1.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    try:
        with SessionLocal() as db:
            comm = player_service.get_or_create_default_community(db)
            for idx in range(4):
                player_service.create_player(
                    db,
                    comm.id,
                    PlayerCreate(
                        display_name=f"BulkB1_{idx}",
                        steam_id64=f"7656119800005500{idx}",
                        premier_rating=14000 + idx * 400,
                    ),
                )
            comm_id = comm.id

        active_now = 0
        max_seen = 0
        cp_ids_seen: list[str] = []

        async def _fake_refresh_ok(db_arg, cid, cpid, force=False, **kwargs):
            nonlocal active_now, max_seen
            active_now += 1
            max_seen = max(max_seen, active_now)
            cp_ids_seen.append(cpid)
            await asyncio.sleep(0.05)
            active_now -= 1
            with SessionLocal() as s:
                prof = player_service.get_player_profile(s, cid, cpid)
            return player_service.RefreshProfileResponse(
                profile=prof,
                status="SUCCESS",
                cache_hit=False,
                alias_changed=False,
                message="OK",
                provider_results=[
                    player_service.ProviderRefreshResultOut(provider="steam_profile", status="SUCCESS", summary="OK")
                ],
            )

        with patch("app.services.player_service.refresh_player_profile", side_effect=_fake_refresh_ok):
            bulk_res = await player_service.refresh_all_players(
                None,
                comm_id,
                force=True,
                session_factory=SessionLocal,
                max_concurrency=2,
            )
        assert bulk_res["total"] == 4
        assert max_seen == 2
        assert all(item["status"] == "SUCCESS" for item in bulk_res["results"])

        # Deterministic failure-isolation check on a specific player ID (never random UUID suffix)
        target_fail_id = cp_ids_seen[0]

        async def _fake_refresh_one_fails(db_arg, cid, cpid, force=False, **kwargs):
            if cpid == target_fail_id:
                raise RuntimeError("simulated single-player provider crash")
            return await _fake_refresh_ok(db_arg, cid, cpid, force=force, **kwargs)

        with patch("app.services.player_service.refresh_player_profile", side_effect=_fake_refresh_one_fails):
            isolated_res = await player_service.refresh_all_players(
                None,
                comm_id,
                force=True,
                session_factory=SessionLocal,
                max_concurrency=2,
            )
        assert isolated_res["total"] == 4
        failed_items = [r for r in isolated_res["results"] if r["status"] == "FAILED"]
        ok_items = [r for r in isolated_res["results"] if r["status"] == "SUCCESS"]
        assert len(failed_items) == 1
        assert len(ok_items) == 3
        assert failed_items[0]["id"] == target_fail_id
    finally:
        engine.dispose()


def test_b2_b3_uncertainty_balance_and_lobby_explanations():
    # Two players have identical normalized strength (~58) via different confidence/coverage
    players = [
        PlayerInput("p1", "AnchorA", "76561198000000001", "STEAM_PARSED", premier_rating=21000, faceit_elo=2100, leetify_rating=0.06, aim_rating=79.0, utility_rating=68.0, stats_sample_size=25, primary_role="AWPer"),
        PlayerInput("p2", "FragB", "76561198000000002", "STEAM_PARSED", premier_rating=19500, faceit_elo=1950, leetify_rating=0.04, aim_rating=74.0, utility_rating=64.0, stats_sample_size=22, primary_role="Entry"),
        PlayerInput("p3", "SolidC", "76561198000000003", "STEAM_PARSED", premier_rating=16000, faceit_elo=1650, leetify_rating=0.01, aim_rating=65.0, utility_rating=72.0, stats_sample_size=18, primary_role="IGL"),
        PlayerInput("p4", "SupportD", "76561198000000004", "STEAM_PARSED", premier_rating=15500, faceit_elo=1600, leetify_rating=0.01, aim_rating=62.0, utility_rating=76.0, stats_sample_size=18, primary_role="Support"),
        PlayerInput("p5", "RiflerE", "76561198000000005", "STEAM_PARSED", premier_rating=15000, aim_rating=61.0, utility_rating=58.0, stats_sample_size=12, primary_role="Rifler"),
        PlayerInput("p6", "RiflerF", "76561198000000006", "STEAM_PARSED", premier_rating=15000, aim_rating=60.0, utility_rating=59.0, stats_sample_size=12, primary_role="Rifler"),
        PlayerInput("p7", "LowConfG", "76561198000000007", "STEAM_PARSED", premier_rating=14500, stats_sample_size=2, stats_stale=True),
        PlayerInput("p8", "LowConfH", "76561198000000008", "STEAM_PARSED", premier_rating=14500, stats_sample_size=2, stats_stale=True),
        PlayerInput("p9", "UnratedI", None, "MANUAL_ONLY"),
        PlayerInput("p10", "UnratedJ", None, "MANUAL_ONLY"),
    ]
    res1 = optimize_teams(players, seed=42)
    res2 = optimize_teams(players, seed=42)
    assert res1.recommended.partition_key == res2.recommended.partition_key
    # Unrated players and low-confidence players should be split 1-1 across teams
    team_a = set(res1.recommended.team_a_ids)
    team_b = set(res1.recommended.team_b_ids)
    assert len(team_a & {"p9", "p10"}) == 1
    assert len(team_b & {"p9", "p10"}) == 1
    assert res1.recommended.objective_components["confidence_gap"] <= 0.15

    exp = res1.explanation
    assert "aim" in exp["aim_utility_comparison"].lower()
    assert "utility" in exp["aim_utility_comparison"].lower()
    assert "premier" in exp["rating_comparison"].lower()
    assert "confidence" in exp["confidence_summary"].lower()
    assert len(exp["grouping_rationale"]) >= 2
    assert "UnratedI" in exp["insufficient_data_players"] or "UnratedJ" in exp["insufficient_data_players"]


def test_b4_communities_invites_roles_and_availability_permissions(tmp_path: Path):
    engine, TestSession, client = _setup_client(tmp_path)
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            # 1. Owner signs up, creates a second private community, issues an invite
            owner_res = client.post(
                "/api/auth/signup",
                json={"email": "b4owner@stackforge.gg", "username": "HostOne", "password": "OwnerPassword123"},
            )
            assert owner_res.status_code == 200
            owner_hdr = {"Authorization": f"Bearer {owner_res.json()['token']}"}

            comm2 = client.post(
                "/api/communities",
                json={"name": "Weekend 10-Man", "description": "Private friends stack", "visibility": "INVITE_ONLY"},
                headers=owner_hdr,
            )
            assert comm2.status_code == 201
            comm2_id = comm2.json()["id"]
            comm2_hdr = {**owner_hdr, "X-Community-Id": comm2_id}

            # Create invite for Weekend 10-Man with MODERATOR alias -> ADMIN
            inv = client.post(
                "/api/community/invites",
                json={"label": "Weekend Invite", "target_role": "MODERATOR", "max_uses": 1, "expires_in_hours": 24},
                headers=comm2_hdr,
            )
            assert inv.status_code == 201
            invite_code = inv.json()["invite_code"]
            assert inv.json()["target_role"] == "ADMIN"

            # 2. Second user signs up without invite -> MEMBER, cannot access private comm2
            m1_res = client.post(
                "/api/auth/signup",
                json={"email": "b4m1@stackforge.gg", "username": "MemberOne", "password": "MemberPassword123"},
            )
            assert m1_res.status_code == 200
            m1_hdr = {"Authorization": f"Bearer {m1_res.json()['token']}"}
            assert client.get("/api/players", headers={**m1_hdr, "X-Community-Id": comm2_id}).status_code == 403

            # 3. Member redeems invite -> gains access to comm2; second user gets 410 used-up
            acc = client.post(f"/api/community/invites/{invite_code}/accept", headers=m1_hdr)
            assert acc.status_code == 200
            assert acc.json()["community_id"] == comm2_id
            assert client.get("/api/players", headers={**m1_hdr, "X-Community-Id": comm2_id}).status_code == 200

            m2_res = client.post(
                "/api/auth/signup",
                json={"email": "b4m2@stackforge.gg", "username": "MemberTwo", "password": "MemberPassword123"},
            )
            m2_hdr = {"Authorization": f"Bearer {m2_res.json()['token']}"}
            assert client.post(f"/api/community/invites/{invite_code}/accept", headers=m2_hdr).status_code == 410

            # 4. Revoke an invite -> 410 on accept
            inv2 = client.post(
                "/api/community/invites",
                json={"label": "Revokable", "target_role": "MEMBER", "max_uses": 5},
                headers=owner_hdr,
            ).json()
            del_res = client.delete(f"/api/community/invites/{inv2['id']}", headers=owner_hdr)
            assert del_res.status_code == 200
            assert del_res.json()["revoked"] is True
            assert client.post(f"/api/community/invites/{inv2['invite_code']}/accept", headers=m2_hdr).status_code == 410

            # 5. Player availability permissions: MEMBER updates only own linked SteamID64 player
            p1 = client.post(
                "/api/players",
                json={"display_name": "LinkedMember", "steam_id64": "76561198000077701"},
                headers=owner_hdr,
            ).json()
            p2 = client.post(
                "/api/players",
                json={"display_name": "OtherPlayer", "steam_id64": "76561198000077702"},
                headers=owner_hdr,
            ).json()

            # Before linking Steam, member gets 403
            assert (
                client.patch(
                    f"/api/players/{p1['id']}/availability",
                    json={"availability_status": "IN_QUEUE", "availability_note": "Ready"},
                    headers=m1_hdr,
                ).status_code
                == 403
            )

            # Unverified self-service Steam claim MUST be rejected (403); host binds verified SteamID64
            unverified_self = client.patch(
                "/api/auth/me/steam",
                json={"steam_input": "76561198000077701"},
                headers=m1_hdr,
            )
            assert unverified_self.status_code == 403

            m1_user_id = m1_res.json()["user"]["id"]
            link_res = client.put(
                f"/api/auth/users/{m1_user_id}/steam",
                json={"steam_input": "76561198000077701"},
                headers=owner_hdr,
            )
            assert link_res.status_code == 200
            assert link_res.json()["linked_steam_id64"] == "76561198000077701"

            # Now MemberOne can update p1 availability, still blocked on p2
            ok_av = client.patch(
                f"/api/players/{p1['id']}/availability",
                json={"availability_status": "IN_QUEUE", "availability_note": "On TS/Discord"},
                headers=m1_hdr,
            )
            assert ok_av.status_code == 200
            assert ok_av.json()["availability_status"] == "IN_QUEUE"
            assert (
                client.patch(
                    f"/api/players/{p2['id']}/availability",
                    json={"availability_status": "UNAVAILABLE"},
                    headers=m1_hdr,
                ).status_code
                == 403
            )

            # Community overview redacts admin users/invites from MEMBER, exposes to OWNER
            m_ov = client.get("/api/community/overview", headers=m1_hdr).json()
            assert m_ov["invites"] == [] and m_ov["users"] == []
            o_ov = client.get("/api/community/overview", headers=owner_hdr).json()
            assert len(o_ov["users"]) >= 3
            assert o_ov["community"]["availability_counts"]["IN_QUEUE"] >= 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
