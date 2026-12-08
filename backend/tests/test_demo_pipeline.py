from __future__ import annotations

import io
import os
import zipfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db, get_session_factory
from app.main import app
from app.migrations import run_migrations
from app.models import PlayerStatSnapshot
from app.services import demo_ingest_service as demo_service
from app.services import player_service, secrets_service
from app.services.demo_parser import DemoParseError, rows_to_parsed

SIDS = [f"765611980000300{i:02d}" for i in range(10)]


def _awpy_rows():
    rows = []
    for i, sid in enumerate(SIDS):
        rows.append(
            {
                "steamid": int(sid), "name": f"D{i}", "rounds_played": 22, "kills": 10 + i, "deaths": 15 - i,
                "assists": 3, "flash_assists": i % 3, "headshot_kills": 5, "headshot_pct": 45.0 + i,
                "opening_kills": i % 4, "opening_deaths": 3 - (i % 4), "traded_deaths": 4, "multikill_2k": 2,
                "multikill_3k": 1, "multikill_4k": 0, "multikill_5k": 0, "kast": 65.0 + i, "adr": 70.0 + 2 * i,
                "clutches_played": 2, "clutches_won": i % 2, "utility_damage": 80 + i * 10, "flashes_thrown": 8,
                "enemies_flashed": 6 + i, "flash_duration_dealt": 12.5,
            }
        )
    rows.append({"steamid": 0, "name": "BOT Kev", "kills": 1, "deaths": 20})
    return rows


def fake_parser(_path):
    return rows_to_parsed(_awpy_rows(), parser_version="awpy-test", map_name="de_cache", rounds_played=22)


def failing_parser(_path):
    raise DemoParseError("Could not parse demo: corrupt header")


@pytest.fixture()
def demo_client(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    run_migrations(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as db:
        player_service.get_or_create_default_community(db)
    secrets_service.set_vault_path_for_tests(tmp_path / "vault.dpapi.json")

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    app.dependency_overrides[get_session_factory] = lambda: Session
    env = {"STACKFORGE_DEMO_DIR": str(tmp_path / "demos"), "STACKFORGE_DEMO_UPLOAD_TOKEN": "zy-secret"}
    with patch.dict(os.environ, env), TestClient(app) as client:
        yield client, Session
    app.dependency_overrides.clear()
    secrets_service.set_vault_path_for_tests(None)


def _register_players(client):
    ids = []
    for i, sid in enumerate(SIDS):
        r = client.post("/api/players", json={"display_name": f"D{i}", "steam_id64": sid})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    return ids


def test_manual_upload_parses_links_players_and_rolls_up_stats(demo_client):
    client, Session = demo_client
    cp_ids = _register_players(client)
    with patch.object(demo_service, "run_parser", fake_parser):
        r = client.post("/api/demos", files={"file": ("night1.dem", io.BytesIO(b"PBDEMS2\x00-fake-bytes"), "application/octet-stream")})
    assert r.status_code == 202, r.text
    demo_id = r.json()["id"]

    detail = client.get(f"/api/demos/{demo_id}").json()
    assert detail["status"] == "PARSED"
    assert detail["map_name"] == "de_cache" and detail["rounds_played"] == 22
    assert len(detail["players"]) == 10  # bot skipped
    linked = {p["community_player_id"] for p in detail["players"]}
    assert linked == set(cp_ids)
    top = detail["players"][0]
    assert top["untraded_deaths"] == max(0, top["deaths"] - top["traded_deaths"])

    with Session() as db:
        snaps = db.scalars(select(PlayerStatSnapshot).where(PlayerStatSnapshot.provider == "community_demo")).all()
        assert len(snaps) == 10
        s9 = next(s for s in snaps if s.adr == 88.0)
        assert s9.kast == 74.0 and s9.sample_size == 1
        assert s9.utility_damage_per_round == round(170 / 22, 4)

    # Demo stats feed the player profile used by the balancer
    prof = client.get(f"/api/players/{cp_ids[9]}/profile")
    assert prof.status_code == 200

    # Same file again is rejected as duplicate
    dup = client.post("/api/demos", files={"file": ("again.dem", io.BytesIO(b"PBDEMS2\x00-fake-bytes"), "application/octet-stream")})
    assert dup.status_code == 409

    # Delete removes rows and the rolling snapshot
    assert client.delete(f"/api/demos/{demo_id}").status_code == 204
    with Session() as db:
        assert db.scalars(select(PlayerStatSnapshot).where(PlayerStatSnapshot.provider == "community_demo")).all() == []


def test_zip_upload_and_parse_failure_is_recorded(demo_client):
    client, _ = demo_client
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("match/night2.dem", b"PBDEMS2\x00-zip-bytes")
    buf.seek(0)
    with patch.object(demo_service, "run_parser", failing_parser):
        r = client.post("/api/demos", files={"file": ("night2.zip", buf, "application/zip")})
    assert r.status_code == 202
    d = client.get(f"/api/demos/{r.json()['id']}").json()
    assert d["original_filename"] == "night2.dem"
    assert d["status"] == "FAILED" and "corrupt header" in d["error"]

    with patch.object(demo_service, "run_parser", fake_parser):
        rp = client.post(f"/api/demos/{d['id']}/reparse")
    assert rp.status_code == 202
    assert client.get(f"/api/demos/{d['id']}").json()["status"] == "PARSED"


def test_rejects_wrong_extension_and_oversize(demo_client):
    client, _ = demo_client
    bad = client.post("/api/demos", files={"file": ("notes.txt", io.BytesIO(b"hi"), "text/plain")})
    assert bad.status_code == 422
    with patch.dict(os.environ, {"STACKFORGE_MAX_DEMO_MB": "1"}):
        big = client.post("/api/demos", files={"file": ("big.dem", io.BytesIO(b"PBDEMS2\x00" + b"x" * (1024 * 1024 + 10)), "application/octet-stream")})
    assert big.status_code == 413


def test_matchzy_upload_requires_token(demo_client):
    client, _ = demo_client
    hdrs = {"MatchZy-FileName": "1234_de_cache.dem", "MatchZy-MatchId": "1234"}
    assert client.post("/api/demos/matchzy", content=b"PBDEMS2\x00-zy", headers=hdrs).status_code == 401
    wrong = client.post("/api/demos/matchzy", content=b"PBDEMS2\x00-zy", headers={**hdrs, "X-StackForge-Upload-Token": "nope"})
    assert wrong.status_code == 401
    with patch.object(demo_service, "run_parser", fake_parser):
        ok = client.post("/api/demos/matchzy", content=b"PBDEMS2\x00-zy", headers={**hdrs, "X-StackForge-Upload-Token": "zy-secret"})
    assert ok.status_code == 202, ok.text
    listed = client.get("/api/demos").json()
    assert listed[0]["source"] == "matchzy" and listed[0]["external_match_id"] == "1234"
    assert listed[0]["status"] == "PARSED"


def test_rejects_csgo_and_non_demo_files_and_accepts_bz2(demo_client):
    import bz2 as _bz2

    client, _ = demo_client
    csgo = client.post("/api/demos", files={"file": ("old.dem", io.BytesIO(b"HL2DEMO\x00legacy"), "application/octet-stream")})
    assert csgo.status_code == 422 and "CS:GO" in csgo.json()["detail"]
    junk = client.post("/api/demos", files={"file": ("junk.dem", io.BytesIO(b"MZ\x90\x00notademo"), "application/octet-stream")})
    assert junk.status_code == 422 and "PBDEMS2" in junk.json()["detail"]
    packed = _bz2.compress(b"PBDEMS2\x00-bz2-bytes")
    with patch.object(demo_service, "run_parser", fake_parser):
        ok = client.post("/api/demos", files={"file": ("night3.dem.bz2", io.BytesIO(packed), "application/octet-stream")})
    assert ok.status_code == 202, ok.text
    d = client.get(f"/api/demos/{ok.json()['id']}").json()
    assert d["original_filename"] == "night3.dem" and d["status"] == "PARSED"


def test_isolated_parser_reports_real_awpy_errors(tmp_path):
    bad = tmp_path / "bad.dem"
    bad.write_bytes(b"PBDEMS2\x00truncated")
    with pytest.raises(DemoParseError):
        demo_service.run_parser(bad)
