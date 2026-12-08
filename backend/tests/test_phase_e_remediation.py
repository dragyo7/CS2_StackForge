from __future__ import annotations

import bz2
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.models import AuditEvent, CommunityPlayer, MatchResult, User
from app.services import auth_service, demo_service
from scripts import backup_db, restore_db


def _setup_client(tmp_path: Path, name: str = "phase_e.db"):
    db_file = tmp_path / name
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
    return db_file, engine, TestSession, TestClient(app)


def test_e1_community_scoped_rbac_isolation_and_global_player_guard(tmp_path: Path):
    auth_service.clear_rate_limits_for_tests()
    _, engine, TestSession, client = _setup_client(tmp_path, "e1.db")
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            # Owner1 bootstraps platform + main-stack OWNER
            owner1 = client.post(
                "/api/auth/signup",
                json={"email": "e1_owner@stackforge.gg", "username": "OwnerOne", "password": "OwnerPassword123"},
            ).json()
            o1_hdr = {"Authorization": f"Bearer {owner1['token']}"}

            # MemberA is regular member in main-stack
            mem_a = client.post(
                "/api/auth/signup",
                json={"email": "e1_mema@stackforge.gg", "username": "MemberA", "password": "MemberPassword123"},
            ).json()
            ma_hdr = {"Authorization": f"Bearer {mem_a['token']}"}

            # Member cannot run admin ops or create communities
            assert client.post("/api/rooms", json={"title": "Member Blocked"}, headers=ma_hdr).status_code == 403
            assert client.post("/api/communities", json={"name": "Member Stack"}, headers=ma_hdr).status_code == 403

            # Owner1 creates Community B and invites ModB with ADMIN role (max_uses=1)
            comm_b = client.post(
                "/api/communities",
                json={"name": "Private Beta Stack", "visibility": "INVITE_ONLY"},
                headers=o1_hdr,
            )
            assert comm_b.status_code == 201
            comm_b_id = comm_b.json()["id"]
            o1_b_hdr = {**o1_hdr, "X-Community-Id": comm_b_id}

            # Add an ADMIN to main-stack, verify ADMIN cannot mint an OWNER invite in main-stack
            client.patch(
                f"/api/auth/users/{mem_a['user']['id']}/role",
                json={"role": "ADMIN"},
                headers=o1_hdr,
            )
            admin_owner_inv = client.post(
                "/api/community/invites",
                json={"label": "Escalate", "target_role": "OWNER", "max_uses": 1},
                headers=ma_hdr,
            )
            assert admin_owner_inv.status_code == 403

            inv_b = client.post(
                "/api/community/invites",
                json={"label": "CommB Admin", "target_role": "ADMIN", "max_uses": 1},
                headers=o1_b_hdr,
            ).json()

            # Sign up ModB using Community B ADMIN invite
            mod_b = client.post(
                "/api/auth/signup",
                json={
                    "email": "e1_modb@stackforge.gg",
                    "username": "ModBeta",
                    "password": "ModPassword123",
                    "invite_code": inv_b["invite_code"],
                },
            )
            assert mod_b.status_code == 200
            assert mod_b.json()["user"]["role"] == "MEMBER"  # Global role stays MEMBER
            mb_hdr = {"Authorization": f"Bearer {mod_b.json()['token']}"}
            mb_b_hdr = {**mb_hdr, "X-Community-Id": comm_b_id}

            # Exhausted invite rejected
            assert client.post(f"/api/community/invites/{inv_b['invite_code']}/accept", headers=ma_hdr).status_code == 410

            # ModBeta IS admin in Community B
            assert client.post("/api/rooms", json={"title": "Beta Room"}, headers=mb_b_hdr).status_code == 201
            users_b = client.get("/api/auth/users", headers=mb_b_hdr)
            assert users_b.status_code == 200
            emails_b = {u["email"] for u in users_b.json()["users"]}
            assert "e1_modb@stackforge.gg" in emails_b
            assert "e1_mema@stackforge.gg" not in emails_b  # Isolated from main-stack users!

            # ModBeta CANNOT access main-stack (default community), forged community ID, or platform-admin endpoints
            assert client.get("/api/players", headers=mb_hdr).status_code == 403
            assert client.post("/api/rooms", json={"title": "Escalate Main"}, headers=mb_hdr).status_code == 403
            assert client.get("/api/players", headers={**mb_hdr, "X-Community-Id": "forged-comm-id"}).status_code == 404
            assert client.get("/api/settings/credentials", headers=mb_b_hdr).status_code == 403
            assert client.get("/api/ops/metrics", headers=mb_b_hdr).status_code == 403

            # Verify OwnerOne ALSO gets blocked from a private community where they have no membership
            from app.models import Community

            with TestSession() as db:
                isolated_comm = Community(name="Isolated Stack", slug="isolated-stack", visibility="PRIVATE")
                db.add(isolated_comm)
                db.commit()
                iso_id = isolated_comm.id
            assert client.get("/api/players", headers={**o1_hdr, "X-Community-Id": iso_id}).status_code == 403

            # Global Player visibility protection across communities sharing SteamID64
            shared_sid = "76561198000099901"
            p_main = client.post(
                "/api/players",
                json={"display_name": "PrivMain", "steam_id64": shared_sid},
                headers=o1_hdr,
            ).json()
            client.patch(
                f"/api/players/{p_main['id']}/card-settings",
                json={"profile_visibility": "PRIVATE"},
                headers=o1_hdr,
            )
            p_beta = client.post(
                "/api/players",
                json={"display_name": "SharedBeta", "steam_id64": shared_sid},
                headers=mb_b_hdr,
            ).json()
            # Community B admin cannot downgrade shared player's PRIVATE profile visibility or rewrite SteamID64
            downgrade = client.patch(
                f"/api/players/{p_beta['id']}/card-settings",
                json={"profile_visibility": "COMMUNITY"},
                headers=mb_b_hdr,
            )
            assert downgrade.status_code == 403
            alter_sid = client.patch(
                f"/api/players/{p_beta['id']}",
                json={"steam_id64": "76561198000099902"},
                headers=mb_b_hdr,
            )
            assert alter_sid.status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        auth_service.clear_rate_limits_for_tests()


def test_e2_privacy_leaks_closed_across_standings_lineups_stats_chemistry_and_steam(tmp_path: Path):
    auth_service.clear_rate_limits_for_tests()
    _, engine, TestSession, client = _setup_client(tmp_path, "e2.db")
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            owner = client.post(
                "/api/auth/signup",
                json={"email": "e2_owner@stackforge.gg", "username": "HostE2", "password": "OwnerPassword123"},
            ).json()
            o_hdr = {"Authorization": f"Bearer {owner['token']}"}
            member = client.post(
                "/api/auth/signup",
                json={"email": "e2_mem@stackforge.gg", "username": "MemE2", "password": "MemberPassword123"},
            ).json()
            m_hdr = {"Authorization": f"Bearer {member['token']}"}

            players = client.post("/api/players/seed-demo", headers=o_hdr).json()
            pids = [p["id"] for p in players[:10]]
            priv_sid = "76561198000055501"
            host_only_sid = "76561198000055502"
            priv_cp = client.patch(f"/api/players/{players[0]['id']}", json={"steam_id64": priv_sid}, headers=o_hdr).json()
            host_only_cp = client.patch(f"/api/players/{players[1]['id']}", json={"steam_id64": host_only_sid}, headers=o_hdr).json()

            # Mark player 0 PRIVATE + add a ProviderSnapshot on player 1 (HOST_ONLY stats)
            client.patch(
                f"/api/players/{priv_cp['id']}/card-settings",
                json={"profile_visibility": "PRIVATE"},
                headers=o_hdr,
            )
            client.patch(
                f"/api/players/{host_only_cp['id']}/card-settings",
                json={"stats_visibility": "HOST_ONLY"},
                headers=o_hdr,
            )
            from app.models import ProviderSnapshot

            with TestSession() as db:
                cp1 = db.scalar(select(CommunityPlayer).where(CommunityPlayer.id == host_only_cp["id"]))
                db.add(
                    ProviderSnapshot(
                        player_id=cp1.player_id,
                        provider="leetify",
                        endpoint_category="profile",
                        player_identity=cp1.player.steam_id64,
                        status="OK",
                        summary_text="Premier 24500 / FACEIT 2300",
                    )
                )
                db.commit()

            # Create room, finalize lineup, record result + scoreboard MVP on HOST_ONLY player
            rm = client.post("/api/rooms", json={"title": "Privacy Cup"}, headers=o_hdr).json()
            client.put(f"/api/rooms/{rm['id']}/roster", json={"community_player_ids": pids}, headers=o_hdr)
            gen = client.post(f"/api/rooms/{rm['id']}/generate", json={"seed": 42}, headers=o_hdr).json()
            prop_id = gen["proposals"][0]["id"]
            fin = client.post(
                f"/api/rooms/{rm['id']}/finalize",
                json={"generation_id": prop_id, "finalized_by": "HostE2"},
                headers=o_hdr,
            ).json()
            share_slug = fin["finalized_lineup"]["share_slug"]
            client.post(
                f"/api/rooms/{rm['id']}/result",
                json={"map_played": "de_mirage", "team_a_score": 13, "team_b_score": 9},
                headers=o_hdr,
            )

            # Archive PRIVATE player -> steam_id64 must still NOT leak in standings/matches!
            client.post(f"/api/players/{priv_cp['id']}/archive?archived=true", headers=o_hdr)
            standings_m = client.get("/api/standings/community", headers=m_hdr).json()
            priv_row = next(r for r in standings_m["standings"] if r["community_player_id"] == priv_cp["id"])
            assert priv_row["steam_id64"] is None
            assert priv_row["avatar_url"] is None
            priv_in_match = next(
                m
                for side in (standings_m["recent_matches"][0]["team_a"], standings_m["recent_matches"][0]["team_b"])
                for m in side
                if m["id"] == priv_cp["id"]
            )
            assert priv_in_match["steam_id64"] is None

            # B & F: finalized_lineup.discord_text and proposals[].explanation omit HOST_ONLY ratings for members & share link
            pub_share = client.get(f"/api/lineups/{share_slug}").json()
            assert "Str " not in pub_share["lineup"]["discord_text"]
            assert priv_cp["steam_id64"] not in json.dumps(pub_share)

            room_m = client.get(f"/api/rooms/{rm['id']}", headers=m_hdr).json()
            assert "Str " not in room_m["finalized_lineup"]["discord_text"]
            prop_exp = room_m["proposals"][0]["explanation"]
            assert "restricted" in prop_exp["rating_comparison"].lower()

            # C: HOST_ONLY provider_statuses must be redacted from MEMBER
            host_only_view = next(p for p in client.get("/api/players", headers=m_hdr).json() if p["id"] == host_only_cp["id"])
            assert host_only_view["provider_statuses"] == []

            # D: GET /api/players/{id}/intelligence hides chemistry for HOST_ONLY players
            intel_m = client.get(f"/api/players/{host_only_cp['id']}/intelligence", headers=m_hdr).json()
            assert intel_m["restricted"] is True
            assert intel_m["maps"] == [] and intel_m["chemistry"] == []

            # F: Feedback rejects foreign community_player_id
            bad_fb = client.post(
                f"/api/rooms/{rm['id']}/proposals/{prop_id}/feedback",
                json={"community_player_id": "nonexistent-cp-id", "feedback_type": "SWAP_REQUEST", "reason": "cross comm"},
                headers=m_hdr,
            )
            assert bad_fb.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        auth_service.clear_rate_limits_for_tests()


@pytest.mark.anyio
async def test_e2_steam_openid_verification_and_uniqueness(tmp_path: Path):
    auth_service.clear_rate_limits_for_tests()
    _, engine, TestSession, client = _setup_client(tmp_path, "e2_openid.db")
    try:
        u1 = client.post(
            "/api/auth/signup",
            json={"email": "oid1@stackforge.gg", "username": "OidOne", "password": "OwnerPassword123"},
        ).json()
        u2 = client.post(
            "/api/auth/signup",
            json={"email": "oid2@stackforge.gg", "username": "OidTwo", "password": "MemberPassword123"},
        ).json()
        u1_hdr = {"Authorization": f"Bearer {u1['token']}"}
        u2_hdr = {"Authorization": f"Bearer {u2['token']}"}

        # Unverified PATCH rejected
        assert client.patch("/api/auth/me/steam", json={"steam_input": "76561198000088801"}, headers=u2_hdr).status_code == 403

        valid_params = {
            "openid.ns": "http://specs.openid.net/auth/2.0",
            "openid.mode": "id_res",
            "openid.op_endpoint": "https://steamcommunity.com/openid/login",
            "openid.claimed_id": "https://steamcommunity.com/openid/id/76561198000088801",
            "openid.return_to": "https://app.stackforge.local/auth/callback",
        }

        async def _mock_fail(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:false\n")

        async def _mock_ok(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:true\n")

        with TestSession() as db:
            p2 = auth_service.Principal(id=u2["user"]["id"], email="oid2@stackforge.gg", username="OidTwo", role="MEMBER")
            with pytest.raises(HTTPException) as bad_sig:
                await auth_service.verify_and_link_steam_openid(
                    db, p2, valid_params, http_transport=httpx.MockTransport(_mock_fail)
                )
            assert bad_sig.value.status_code == 403

            sid = await auth_service.verify_and_link_steam_openid(
                db, p2, valid_params, http_transport=httpx.MockTransport(_mock_ok)
            )
            assert sid == "76561198000088801"

            # Second user cannot bind the same SteamID64 (409 conflict)
            p1 = auth_service.Principal(id=u1["user"]["id"], email="oid1@stackforge.gg", username="OidOne", role="OWNER")
            with pytest.raises(HTTPException) as dup:
                await auth_service.verify_and_link_steam_openid(
                    db, p1, valid_params, http_transport=httpx.MockTransport(_mock_ok)
                )
            assert dup.value.status_code == 409

        # Safe unlinking via PATCH /api/auth/me/steam with null still allowed
        assert client.patch("/api/auth/me/steam", json={"steam_input": None}, headers=u2_hdr).status_code == 200
        assert client.get("/api/auth/me", headers=u2_hdr).json()["user"]["linked_steam_id64"] is None

        # Admin bind enforces uniqueness too
        assert client.put(
            f"/api/auth/users/{u1['user']['id']}/steam",
            json={"steam_input": "76561198000088802"},
            headers=u1_hdr,
        ).status_code == 200
        assert client.put(
            f"/api/auth/users/{u2['user']['id']}/steam",
            json={"steam_input": "76561198000088802"},
            headers=u1_hdr,
        ).status_code == 409
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        auth_service.clear_rate_limits_for_tests()


def test_e3_match_voiding_room_state_reconciliation_and_elo_recalc(tmp_path: Path):
    auth_service.clear_rate_limits_for_tests()
    _, engine, TestSession, client = _setup_client(tmp_path, "e3.db")
    try:
        owner = client.post(
            "/api/auth/signup",
            json={"email": "e3@stackforge.gg", "username": "HostE3", "password": "OwnerPassword123"},
        ).json()
        hdr = {"Authorization": f"Bearer {owner['token']}"}
        players = client.post("/api/players/seed-demo", headers=hdr).json()
        pids = [p["id"] for p in players[:10]]

        rm = client.post("/api/rooms", json={"title": "Void Lifecycle"}, headers=hdr).json()
        client.put(f"/api/rooms/{rm['id']}/roster", json={"community_player_ids": pids}, headers=hdr)
        gen = client.post(f"/api/rooms/{rm['id']}/generate", json={"seed": 42}, headers=hdr).json()
        prop_id = gen["proposals"][0]["id"]
        fin = client.post(
            f"/api/rooms/{rm['id']}/finalize",
            json={"generation_id": prop_id, "finalized_by": "HostE3"},
            headers=hdr,
        ).json()
        team_a_ids = [m["id"] for m in fin["finalized_lineup"]["team_a"]]

        client.post(
            f"/api/rooms/{rm['id']}/result",
            json={
                "map_played": "de_mirage",
                "team_a_score": 13,
                "team_b_score": 7,
                "demo_reference": "demos/match1.dem",
            },
            headers=hdr,
        )
        # Moderator correction without demo_reference preserves existing demo_reference & ANALYZED status
        corr = client.post(
            f"/api/rooms/{rm['id']}/result",
            json={
                "map_played": "de_mirage",
                "team_a_score": 13,
                "team_b_score": 8,
                "allow_moderator_correction": True,
                "correction_reason": "Round 21 score tweak",
            },
            headers=hdr,
        )
        assert corr.status_code == 201
        assert corr.json()["status"] == "ANALYZED"
        assert corr.json()["result"]["demo_reference"] == "demos/match1.dem"

        client.post(
            f"/api/rooms/{rm['id']}/player-stats",
            json={"player_stats": [{"community_player_id": team_a_ids[0], "kills": 25, "deaths": 12, "adr": 105.0}]},
            headers=hdr,
        )
        assert client.get("/api/standings/community", headers=hdr).json()["total_matches_recorded"] == 1

        # Void result -> reconciles room.status to FINALIZED, allows reopen, resets Elo/MVP/matches while keeping DB row
        v1 = client.post(f"/api/rooms/{rm['id']}/result/void", json={"reason": "Invalid server config"}, headers=hdr)
        assert v1.status_code == 200
        room_after = client.get(f"/api/rooms/{rm['id']}", headers=hdr).json()
        assert room_after["status"] == "FINALIZED"

        # Repeated voiding is rejected cleanly with 409; scoreboard stats on voided room -> 409
        assert client.post(f"/api/rooms/{rm['id']}/result/void", json={"reason": "Again"}, headers=hdr).status_code == 409
        assert (
            client.post(
                f"/api/rooms/{rm['id']}/player-stats",
                json={"player_stats": [{"community_player_id": team_a_ids[0], "kills": 25, "deaths": 12}]},
                headers=hdr,
            ).status_code
            == 409
        )

        standings_after = client.get("/api/standings/community", headers=hdr).json()
        assert standings_after["total_matches_recorded"] == 0
        assert standings_after["standings"] == []

        # Room can now be reopened cleanly!
        reopen = client.post(f"/api/rooms/{rm['id']}/reopen", headers=hdr)
        assert reopen.status_code == 200
        assert reopen.json()["status"] == "REVIEWING"

        # MatchResult row preserved for auditability
        with TestSession() as db:
            mr = db.scalar(select(MatchResult).where(MatchResult.room_id == rm["id"]))
            assert mr is not None and mr.validation_status == "VOIDED"
            audits = db.scalars(select(AuditEvent).where(AuditEvent.room_id == rm["id"], AuditEvent.event_type == "MATCH_RESULT_VOIDED")).all()
            assert len(audits) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        auth_service.clear_rate_limits_for_tests()


def test_e4_e5_e6_backup_fail_closed_rate_limit_concurrency_and_demo_windows_cleanup(tmp_path: Path):
    # E4: Backup/restore fail-closed & rollback preservation
    db_file = tmp_path / "src.db"
    eng = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=eng)
    run_migrations(eng)
    TestSession = sessionmaker(bind=eng)
    with TestSession() as db:
        db.add(User(email="bk@stackforge.gg", username="BkUser", password_hash="x", role="OWNER"))
        db.commit()
    eng.dispose()

    bdir = tmp_path / "bks"
    plain_bk = backup_db.backup_sqlite_database(db_file, bdir, encrypt=False)
    bk_path = Path(plain_bk["backup_path"])

    # Missing manifest -> fail closed
    raw_copy = tmp_path / "orphan.db"
    raw_copy.write_bytes(bk_path.read_bytes())
    with pytest.raises(FileNotFoundError, match="Mandatory backup manifest missing"):
        restore_db.restore_sqlite_backup(raw_copy, tmp_path / "t1.db")

    # Corrupt manifest JSON -> ValueError
    bad_m = tmp_path / "bad.manifest.json"
    bad_m.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="Corrupt backup manifest"):
        restore_db.restore_sqlite_backup(bk_path, tmp_path / "t2.db", manifest_file=bad_m)

    # Engine mismatch -> ValueError
    pg_m = tmp_path / "pg.manifest.json"
    pg_m.write_text(json.dumps({"sha256": plain_bk["sha256"], "engine": "postgresql", "encrypted": False, "bytes": plain_bk["bytes"]}))
    with pytest.raises(ValueError, match="Backup engine mismatch"):
        restore_db.restore_sqlite_backup(bk_path, tmp_path / "t3.db", manifest_file=pg_m)

    # Encrypt without STACKFORGE_VAULT_KEY -> fail before leaving plaintext artifacts in bdir
    existing_files = set(bdir.iterdir())
    with patch.dict("os.environ", {"STACKFORGE_VAULT_KEY": ""}):
        with pytest.raises(RuntimeError, match="STACKFORGE_VAULT_KEY"):
            backup_db.backup_sqlite_database(db_file, bdir, encrypt=True)
    assert set(bdir.iterdir()) == existing_files

    # Failed restore with force=True must NOT corrupt/overwrite existing target DB
    target_existing = tmp_path / "existing.db"
    restore_db.restore_sqlite_backup(bk_path, target_existing)
    orig_bytes = target_existing.read_bytes()
    with patch.dict("os.environ", {"STACKFORGE_VAULT_KEY": "k1"}):
        enc_bk = backup_db.backup_sqlite_database(db_file, bdir, encrypt=True)
    with patch.dict("os.environ", {"STACKFORGE_VAULT_KEY": "wrong"}):
        with pytest.raises(InvalidToken):
            restore_db.restore_sqlite_backup(Path(enc_bk["backup_path"]), target_existing, force=True)
    assert target_existing.read_bytes() == orig_bytes

    # E5: Concurrent rate limit thread safety (strictly max_calls succeed, remainder 429)
    auth_service.clear_rate_limits_for_tests()

    def _hit(_idx: int) -> int:
        try:
            auth_service.check_rate_limit("concurrent_bucket", max_calls=5, window_seconds=60, detail="limited")
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(_hit, range(24)))
    assert outcomes.count(200) == 5
    assert outcomes.count(429) == 19
    auth_service.clear_rate_limits_for_tests()

    # E6: Windows-compatible closed temp file lifecycle + cleanup on error + bz2 bomb rejection
    captured: list[Path] = []

    def _exclusive_read_ok(p: str) -> dict:
        captured.append(Path(p))
        # Proves OS descriptor is closed (readable & re-openable on Windows)
        data = Path(p).read_bytes()
        assert data.startswith(b"PBDEMS2")
        return {"ok": True}

    res = demo_service._with_closed_temp_demo(b"PBDEMS2\x00" + b"A" * 16, _exclusive_read_ok)
    assert res["ok"] is True
    assert not captured[0].exists()

    def _fail_cb(p: str) -> dict:
        captured.append(Path(p))
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        demo_service._with_closed_temp_demo(b"PBDEMS2\x00" + b"A" * 16, _fail_cb)
    assert not captured[1].exists()

    bomb = bz2.compress(b"PBDEMS2\x00" + (b"\x00" * 2048))
    with patch("app.services.demo_service.MAX_DECOMPRESSED_DEMO_BYTES", 512):
        with pytest.raises(HTTPException) as exc_bomb:
            demo_service._decompress_bz2_bounded(bomb, max_bytes=512)
        assert exc_bomb.value.status_code == 413
