from __future__ import annotations

import bz2
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.models import PlayerMatchRecord
from app.services import demo_service


def _setup_client(tmp_path: Path):
    db_file = tmp_path / "phase_c.db"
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


def test_c1_c2_c3_c4_map_intel_chemistry_elo_duplicates_and_mvp(tmp_path: Path):
    engine, TestSession, client = _setup_client(tmp_path)
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            owner = client.post(
                "/api/auth/signup",
                json={"email": "c_owner@stackforge.gg", "username": "CHost", "password": "OwnerPassword123"},
            ).json()
            hdr = {"Authorization": f"Bearer {owner['token']}"}

            players = client.post("/api/players/seed-demo", headers=hdr).json()
            pids = [p["id"] for p in players[:10]]
            p0_pid = players[0]["player_id"]

            # Seed external match records for p0: 2 on de_nuke (insufficient <3) and 4 on de_mirage (4 wins)
            with TestSession() as db:
                now = datetime.now(timezone.utc)
                for idx in range(2):
                    db.add(
                        PlayerMatchRecord(
                            player_id=p0_pid,
                            provider="leetify",
                            external_match_id=f"nuke-{idx}",
                            map_name="de_nuke",
                            outcome="win",
                            adr=92.0,
                            kd_ratio=1.35,
                            played_at=now - timedelta(days=idx + 1),
                        )
                    )
                for idx in range(4):
                    db.add(
                        PlayerMatchRecord(
                            player_id=p0_pid,
                            provider="leetify",
                            external_match_id=f"mirage-{idx}",
                            map_name="de_mirage",
                            outcome="win",
                            adr=88.0,
                            kd_ratio=1.28,
                            hs_pct=52.0,
                            played_at=now - timedelta(days=idx + 3),
                        )
                    )
                db.commit()

            # Check C1 map intelligence sample gating
            intel = client.get(f"/api/players/{pids[0]}/intelligence", headers=hdr).json()
            nuke_row = next(m for m in intel["maps"] if m["map_name"] == "de_nuke")
            mirage_row = next(m for m in intel["maps"] if m["map_name"] == "de_mirage")
            assert nuke_row["matches"] == 2
            assert nuke_row["win_rate"] is None
            assert nuke_row["confidence_tier"] == "INSUFFICIENT"
            assert mirage_row["matches"] == 4
            assert mirage_row["win_rate"] == 100.0
            assert mirage_row["confidence_tier"] == "LOW"

            # Play 3 matches in 3 rooms with Team A = pids[:5], Team B = pids[5:]
            # Test duplicate submission protection, MVP, Elo update, Chemistry threshold
            room_ids = []
            for m_idx, map_name in enumerate(("de_mirage", "de_inferno", "de_ancient")):
                rm = client.post("/api/rooms", json={"title": f"C3 Match {m_idx}"}, headers=hdr).json()
                room_ids.append(rm["id"])
                client.put(f"/api/rooms/{rm['id']}/roster", json={"community_player_ids": pids}, headers=hdr)
                # Lock pids[:5] on A, pids[5:] on B so teammate chemistry accumulates identically over 3 matches
                for pid in pids[:5]:
                    client.put(f"/api/rooms/{rm['id']}/players/{pid}/lock", json={"locked_team": "A"}, headers=hdr)
                for pid in pids[5:]:
                    client.put(f"/api/rooms/{rm['id']}/players/{pid}/lock", json={"locked_team": "B"}, headers=hdr)
                gen = client.post(f"/api/rooms/{rm['id']}/generate", json={"seed": 42}, headers=hdr).json()
                prop_id = gen["proposals"][0]["id"]
                client.post(f"/api/rooms/{rm['id']}/finalize", json={"generation_id": prop_id, "finalized_by": "CHost"}, headers=hdr)

                # Reject 0-0 invalid score
                zero_res = client.post(
                    f"/api/rooms/{rm['id']}/result",
                    json={"map_played": map_name, "team_a_score": 0, "team_b_score": 0},
                    headers=hdr,
                )
                assert zero_res.status_code == 422

                ok_res = client.post(
                    f"/api/rooms/{rm['id']}/result",
                    json={"map_played": map_name, "team_a_score": 13, "team_b_score": 8},
                    headers=hdr,
                )
                assert ok_res.status_code == 201

            # Duplicate result submission on room 0 without moderator flag must return 409 Conflict
            dup_res = client.post(
                f"/api/rooms/{room_ids[0]}/result",
                json={"map_played": "de_mirage", "team_a_score": 13, "team_b_score": 11},
                headers=hdr,
            )
            assert dup_res.status_code == 409

            # Moderator correction without reason -> 422; with reason -> 201
            bad_corr = client.post(
                f"/api/rooms/{room_ids[0]}/result",
                json={"map_played": "de_mirage", "team_a_score": 13, "team_b_score": 10, "allow_moderator_correction": True},
                headers=hdr,
            )
            assert bad_corr.status_code == 422
            ok_corr = client.post(
                f"/api/rooms/{room_ids[0]}/result",
                json={
                    "map_played": "de_mirage",
                    "team_a_score": 13,
                    "team_b_score": 10,
                    "allow_moderator_correction": True,
                    "correction_reason": "Verified OT score from server log",
                },
                headers=hdr,
            )
            assert ok_corr.status_code == 201

            # C4: Submit real scoreboard stats for room 0 and check deterministic MVP (no invented MVPs on rooms 1 & 2)
            mvp_res = client.post(
                f"/api/rooms/{room_ids[0]}/player-stats",
                json={
                    "player_stats": [
                        {"community_player_id": pids[0], "kills": 27, "deaths": 14, "assists": 5, "adr": 108.4, "clutch_wins": 2},
                        {"community_player_id": pids[1], "kills": 16, "deaths": 16, "assists": 4, "adr": 74.0},
                    ]
                },
                headers=hdr,
            )
            assert mvp_res.status_code == 200
            assert mvp_res.json()["mvp"]["community_player_id"] == pids[0]

            matches_data = client.get("/api/community/matches", headers=hdr).json()
            assert matches_data["total_matches_recorded"] == 3
            m0 = next(m for m in matches_data["matches"] if m["room_id"] == room_ids[0])
            m1 = next(m for m in matches_data["matches"] if m["room_id"] == room_ids[1])
            assert m0["mvp"]["community_player_id"] == pids[0]
            assert m1["mvp"] is None

            # C3: Community Elo reflects team-expected updates + confidence + MVP count, separate from Premier
            standings = client.get("/api/standings/community", headers=hdr).json()
            s_p0 = next(r for r in standings["standings"] if r["community_player_id"] == pids[0])
            s_p5 = next(r for r in standings["standings"] if r["community_player_id"] == pids[5])
            assert s_p0["community_internal_rating"] > 1030.0
            assert s_p5["community_internal_rating"] < 970.0
            assert s_p0["elo_tier"] == "CALIBRATING"
            assert s_p0["mvp_count"] == 1

            # Moderator Elo adjustment & voiding work cleanly
            adj = client.post(
                "/api/community/elo/adjust",
                json={"community_player_id": pids[5], "delta": 25.0, "reason": "Disconnect sub calibration"},
                headers=hdr,
            )
            assert adj.status_code == 200

            # C2: Chemistry across 3 matches -> sample >= 3 produces score & insight
            chem = client.get("/api/community/chemistry", headers=hdr).json()
            assert chem["total_matches_analyzed"] == 3
            a_pair = next(
                p for p in chem["pairs"] if {p["player_a_id"], p["player_b_id"]} == {pids[0], pids[1]}
            )
            assert a_pair["shared_matches"] == 3
            assert a_pair["win_rate"] == 100.0
            assert a_pair["chemistry_score"] is not None and a_pair["chemistry_score"] > 60.0

            # Voiding room 2 drops total matches back to 2 -> chemistry drops below threshold (None)
            void_res = client.post(
                f"/api/rooms/{room_ids[2]}/result/void",
                json={"reason": "Server crashed mid-half"},
                headers=hdr,
            )
            assert void_res.status_code == 200
            chem_after_void = client.get("/api/community/chemistry", headers=hdr).json()
            assert chem_after_void["total_matches_analyzed"] == 2
            a_pair_after = next(
                p for p in chem_after_void["pairs"] if {p["player_a_id"], p["player_b_id"]} == {pids[0], pids[1]}
            )
            assert a_pair_after["chemistry_score"] is None
            assert a_pair_after["confidence_tier"] == "INSUFFICIENT"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.anyio
async def test_c5_demo_validation_and_isolated_analysis(tmp_path: Path):
    # Path traversal / bad extension / empty / Source1 / invalid header / corrupt bz2
    with pytest.raises(HTTPException) as e1:
        demo_service.validate_demo_upload("../../etc/passwd.dem", b"PBDEMS2\x00" + b"0" * 32)
    assert e1.value.status_code == 422

    with pytest.raises(HTTPException) as e2:
        demo_service.validate_demo_upload("notes.txt", b"hello")
    assert e2.value.status_code == 422

    with pytest.raises(HTTPException) as e3:
        demo_service.validate_demo_upload("csgo.dem", b"HL2DEMO\x00" + b"0" * 32)
    assert e3.value.status_code == 422

    with pytest.raises(HTTPException) as e4:
        demo_service.validate_demo_upload("junk.dem", b"NOTADEMO" + b"0" * 32)
    assert e4.value.status_code == 422

    with pytest.raises(HTTPException) as e5:
        demo_service.validate_demo_upload("bad.dem.bz2", b"not-valid-bz2")
    assert e5.value.status_code == 422

    # Oversize upload rejected with 413
    with patch("app.services.demo_service.MAX_DEMO_BYTES", 32):
        with pytest.raises(HTTPException) as e6:
            demo_service.validate_demo_upload("huge.dem", b"PBDEMS2\x00" + b"0" * 64)
        assert e6.value.status_code == 413

    # Valid compressed .dem.bz2 passes validation & returns honest PARSER_NOT_INSTALLED (no fabricated stats)
    valid_raw = b"PBDEMS2\x00" + b"\x01\x02\x03\x04" * 16
    valid_bz2 = bz2.compress(valid_raw)
    with patch("app.services.demo_service._installed_demo_parser", return_value=None):
        res_no_parser = await demo_service.analyze_demo_upload("match_test.dem.bz2", valid_bz2)
    assert res_no_parser["status"] == "PARSER_NOT_INSTALLED"
    assert res_no_parser["players"] == []
    assert res_no_parser["validation"]["header"] == "PBDEMS2"
    assert res_no_parser["validation"]["compressed_bz2"] is True

    # Injected parser extracts match stats cleanly
    res_parsed = await demo_service.analyze_demo_upload(
        "match_test.dem",
        valid_raw,
        parser_fn=lambda data: {
            "parser": "mock_demoparser2",
            "map_name": "de_mirage",
            "players": [{"steam_id64": "76561198000000001", "kills": 24, "deaths": 15}],
        },
    )
    assert res_parsed["status"] == "ANALYZED"
    assert res_parsed["map_name"] == "de_mirage"
    assert res_parsed["players"][0]["kills"] == 24

    # Test API endpoint /api/demos/analyze with invalid vs valid demo upload
    engine, _, client = _setup_client(tmp_path)
    try:
        owner = client.post(
            "/api/auth/signup",
            json={"email": "demo@stackforge.gg", "username": "DemoHost", "password": "OwnerPassword123"},
        ).json()
        hdr = {"Authorization": f"Bearer {owner['token']}"}
        bad_up = client.post(
            "/api/demos/analyze",
            files={"file": ("bad.dem", b"INVALID" + b"0" * 32, "application/octet-stream")},
            headers=hdr,
        )
        assert bad_up.status_code == 422

        with patch("app.services.demo_service._installed_demo_parser", return_value=None):
            ok_up = client.post(
                "/api/demos/analyze",
                files={"file": ("valid.dem.bz2", valid_bz2, "application/octet-stream")},
                headers=hdr,
            )
        assert ok_up.status_code == 200
        assert ok_up.json()["validation"]["header"] == "PBDEMS2"

        # With the bundled awpy parser, a valid header over junk content is rejected (no fabricated stats)
        junk_up = client.post(
            "/api/demos/analyze",
            files={"file": ("junk.dem.bz2", valid_bz2, "application/octet-stream")},
            headers=hdr,
        )
        assert junk_up.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
