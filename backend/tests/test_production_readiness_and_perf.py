from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import normalize_database_url
from app.database import Base, build_engine
from app.migrations import run_migrations
from app.optimizer.engine import optimize_teams
from app.optimizer.normalizer import PlayerInput
from app.providers.base import ProviderResult
from app.services import player_service, refresh_coordinator, secrets_service
from app.schemas import PlayerCreate


def _temp_session_factory(tmp_path: Path):
    db_file = tmp_path / "perf_test.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    from sqlalchemy.orm import sessionmaker

    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def test_postgres_url_normalization_and_migrations_dialect_support(tmp_path: Path):
    assert normalize_database_url("postgres://user:pw@host/db?sslmode=require") == (
        "postgresql+psycopg://user:pw@host/db?sslmode=require"
    )
    assert normalize_database_url("postgresql://user:pw@host/db") == "postgresql+psycopg://user:pw@host/db"
    assert normalize_database_url("postgresql+psycopg://user:pw@host/db") == "postgresql+psycopg://user:pw@host/db"
    assert normalize_database_url("sqlite:///./stackforge.db") == "sqlite:///./stackforge.db"

    engine, _ = _temp_session_factory(tmp_path)
    # Re-running migrations repeatedly must stay idempotent without PRAGMA dependency errors
    run_migrations(engine)
    engine.dispose()


def test_batched_list_players_matches_single_hydration_and_eliminates_n_plus_one(tmp_path: Path):
    engine, SessionLocal = _temp_session_factory(tmp_path)
    try:
        with SessionLocal() as db:
            comm = player_service.get_or_create_default_community(db)
            created_ids = []
            for idx in range(12):
                p = player_service.create_player(
                    db,
                    comm.id,
                    PlayerCreate(
                        display_name=f"BatchPlayer{idx:02d}",
                        steam_id64=f"7656119800001{idx:04d}",
                        premier_rating=12000 + idx * 500,
                        faceit_elo=1400 + idx * 50,
                        leetify_rating=-0.01 + idx * 0.005,
                        primary_role="Rifler" if idx % 2 == 0 else "AWPer",
                    ),
                )
                created_ids.append(p.id)
                player_service.add_stat_snapshot(
                    db,
                    comm.id,
                    p.id,
                    __import__("app.schemas", fromlist=["StatSnapshotCreate"]).StatSnapshotCreate(
                        provider="leetify",
                        scope="recent",
                        sample_size=20,
                        matches_played=20,
                        win_rate=52.0 + idx * 0.5,
                        kd_ratio=1.0 + idx * 0.03,
                        adr=75.0 + idx * 1.5,
                        hs_pct=45.0,
                    ),
                )

            t0 = time.perf_counter()
            batched = player_service.list_players(db, comm.id)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert len(batched) == 12
            assert elapsed_ms < 500.0

            from sqlalchemy import select
            from sqlalchemy.orm import joinedload
            from app.models import CommunityPlayer

            cps = db.scalars(
                select(CommunityPlayer)
                .options(joinedload(CommunityPlayer.player))
                .where(CommunityPlayer.id.in_(created_ids))
            ).all()
            single_map = {p_out.id: p_out for p_out in [player_service.to_player_out(db, cp) for cp in cps]}
            for item in batched:
                assert item.model_dump() == single_map[item.id].model_dump()
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_concurrent_four_provider_refresh_and_auto_refresh_on_create(tmp_path: Path):
    engine, SessionLocal = _temp_session_factory(tmp_path)
    refresh_coordinator._in_flight.clear()
    refresh_coordinator._last_call_at.clear()

    class _SlowSteam:
        is_configured = True

        async def resolve_vanity_url(self, vanity: str):
            return "76561198000099901", "OK"

        async def fetch_summaries(self, sids):
            await asyncio.sleep(0.22)
            return {
                sids[0]: ProviderResult(
                    provider="steam_profile",
                    status="OK",
                    summary="FastPersona (Public)",
                    data={"persona_name": "FastPersona", "avatar_url": "https://example.com/a.jpg"},
                )
            }

        async def fetch_bans(self, sids):
            await asyncio.sleep(0.22)
            return {
                sids[0]: ProviderResult(
                    provider="steam_bans",
                    status="OK",
                    summary="0 VAC / 0 game bans",
                    data={"vac_banned": False, "number_of_game_bans": 0},
                )
            }

    class _SlowFaceit:
        is_configured = True

        async def fetch_by_steam_id64(self, sid):
            await asyncio.sleep(0.22)
            return ProviderResult(
                provider="faceit",
                status="OK",
                summary="FACEIT Lv8",
                data={
                    "faceit_elo": 1780,
                    "skill_level": 8,
                    "combat_stats": {"matches_played": 45, "win_rate": 54.0, "kd_ratio": 1.18, "adr": 84.5, "hs_pct": 49.0},
                },
            )

    class _SlowLeetify:
        api_key = None

        async def fetch_by_steam_id64(self, sid):
            await asyncio.sleep(0.22)
            return ProviderResult(
                provider="leetify",
                status="OK",
                summary="Leetify +0.03",
                data={
                    "leetify_id": "lt-fast-1",
                    "leetify_rating": 0.03,
                    "premier_rating": 18200,
                    "aim_rating": 72.0,
                    "utility_rating": 65.0,
                    "positioning_rating": 68.0,
                    "combat_stats_recent10": {"matches_played": 10, "win_rate": 60.0, "kd_ratio": 1.25, "adr": 88.0, "hs_pct": 51.0},
                    "recent_matches": [
                        {"external_match_id": "m1", "map_name": "de_mirage", "outcome": "win", "kd_ratio": 1.3, "adr": 90.0}
                    ],
                },
            )

    class _SlowCSWatch:
        async def fetch_player(self, sid):
            await asyncio.sleep(0.22)
            return ProviderResult(
                provider="cswatch",
                status="OK",
                summary="Reputation 92/100 (low)",
                data={"reputation_score": 92, "risk_level": "low", "profile_url": f"https://cswatch.gg/player/{sid}"},
            )

    try:
        with SessionLocal() as db:
            comm = player_service.get_or_create_default_community(db)
            created = await player_service.create_player_with_resolution(
                db,
                comm.id,
                PlayerCreate(display_name="SpeedTest", steam_profile_url="https://steamcommunity.com/id/speedtest"),
                steam_provider=_SlowSteam(),  # type: ignore[arg-type]
                auto_refresh=False,
            )
            assert created.steam_id64 == "76561198000099901"

            t0 = time.perf_counter()
            refreshed = await player_service.refresh_player_profile(
                db,
                comm.id,
                created.id,
                force=True,
                steam_provider=_SlowSteam(),  # type: ignore[arg-type]
                faceit_provider=_SlowFaceit(),  # type: ignore[arg-type]
                leetify_provider=_SlowLeetify(),  # type: ignore[arg-type]
                cswatch_provider=_SlowCSWatch(),  # type: ignore[arg-type]
            )
            elapsed = time.perf_counter() - t0
            # Serial execution of 5 * 0.22s calls would take >= 1.10s; concurrent gather must be well below 0.65s
            assert elapsed < 0.65, f"Expected concurrent refresh <0.65s, took {elapsed:.3f}s"
            assert refreshed.status == "SUCCESS"
            assert refreshed.profile.player.steam_persona_name == "FastPersona"
            assert refreshed.profile.player.premier_rating == 18200
            assert refreshed.profile.player.faceit_elo == 1780
            assert refreshed.profile.player.normalized_strength is not None
            assert len(refreshed.profile.match_records) == 1

            # Second immediate non-forced call must hit TTL cache rapidly
            t1 = time.perf_counter()
            cached = await player_service.refresh_player_profile(
                db,
                comm.id,
                created.id,
                force=False,
                steam_provider=_SlowSteam(),  # type: ignore[arg-type]
                faceit_provider=_SlowFaceit(),  # type: ignore[arg-type]
                leetify_provider=_SlowLeetify(),  # type: ignore[arg-type]
                cswatch_provider=_SlowCSWatch(),  # type: ignore[arg-type]
            )
            cache_ms = (time.perf_counter() - t1) * 1000.0
            assert cached.cache_hit is True
            assert cache_ms < 150.0

            # Also verify auto_refresh=True triggers automatic enrichment right on player creation
            with (
                patch("app.services.player_service.FaceitProvider", return_value=_SlowFaceit()),
                patch("app.services.player_service.LeetifyProvider", return_value=_SlowLeetify()),
                patch("app.services.player_service.CSWatchProvider", return_value=_SlowCSWatch()),
            ):
                auto_created = await player_service.create_player_with_resolution(
                    db,
                    comm.id,
                    PlayerCreate(display_name="AutoEnrich", steam_id64="76561198000099902"),
                    steam_provider=_SlowSteam(),  # type: ignore[arg-type]
                    auto_refresh=True,
                )
            assert auto_created.steam_persona_name == "FastPersona"
            assert auto_created.premier_rating == 18200
            assert auto_created.normalized_strength is not None
    finally:
        engine.dispose()


def test_optimizer_126_partitions_performance_and_determinism():
    players = [
        PlayerInput(
            community_player_id=f"p{i}",
            display_name=f"Player{i}",
            steam_id64=f"765611980000000{i:02d}",
            identity_status="STEAM_RESOLVED",
            premier_rating=11000 + i * 1100,
            faceit_elo=1200 + i * 95,
            leetify_rating=-0.03 + i * 0.008,
            aim_rating=45.0 + i * 3.5,
            utility_rating=40.0 + i * 3.0,
            positioning_rating=48.0 + i * 2.5,
            adr=64.0 + i * 3.2,
            kd_ratio=0.82 + i * 0.06,
            primary_role=("AWPer", "IGL", "Entry", "Support", "Lurker", "Rifler")[i % 6],
        )
        for i in range(10)
    ]
    t0 = time.perf_counter()
    res1 = optimize_teams(players, seed=42)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    res2 = optimize_teams(players, seed=42)

    assert res1.total_partitions_evaluated == 126
    assert elapsed_ms < 250.0, f"126-partition optimization took {elapsed_ms:.2f}ms"
    assert res1.recommended.partition_key == res2.recommended.partition_key
    assert res1.recommended.objective_score == res2.recommended.objective_score


def test_spa_bundle_serving_and_api_404_isolation(tmp_path: Path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>StackForge SPA</body></html>", encoding="utf-8")
    (assets / "app.js").write_text("console.log('ok');", encoding="utf-8")

    with patch.dict(os.environ, {"STACKFORGE_FRONTEND_DIST": str(dist)}):
        from app import main as app_main
        import importlib

        importlib.reload(app_main)
        try:
            with TestClient(app_main.app) as client:
                health = client.get("/api/health")
                assert health.status_code == 200
                assert health.json()["frontend_bundle"] == "mounted"

                root = client.get("/")
                assert root.status_code == 200
                assert "StackForge SPA" in root.text

                asset = client.get("/assets/app.js")
                assert asset.status_code == 200
                assert "console.log('ok')" in asset.text

                missing_api = client.get("/api/does-not-exist")
                assert missing_api.status_code == 404
        finally:
            os.environ.pop("STACKFORGE_FRONTEND_DIST", None)
            importlib.reload(app_main)
