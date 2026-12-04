from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.main import app
from app.migrations import run_migrations
from app.models import ProviderSnapshot, TrustSignal
from app.providers.base import ProviderResult
from app.schemas import PlayerCreate
from app.services import import_service, ops_service, player_service, refresh_coordinator, room_service


def _isolated_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    run_migrations(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine, SessionLocal


def test_async_refresh_route_releases_db_session_before_external_await():
    refresh_coordinator._last_call_at.clear()
    refresh_coordinator._provider_windows.clear()
    refresh_coordinator._in_flight.clear()
    engine, SessionLocal = _isolated_session()
    active_sessions = 0
    observed_active_during_http: list[int] = []

    def _override_get_db():
        nonlocal active_sessions
        db = SessionLocal()
        active_sessions += 1
        try:
            yield db
        finally:
            active_sessions -= 1
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    with SessionLocal() as db:
        comm = player_service.get_or_create_default_community(db)
        created = player_service.create_player(
            db,
            comm.id,
            PlayerCreate(display_name="PoolSafe", steam_id64="76561198000012345"),
        )

    async def _fake_steam_sum(self, sids):
        observed_active_during_http.append(active_sessions)
        await asyncio.sleep(0.01)
        return {
            sids[0]: ProviderResult(
                provider="steam_profile",
                status="OK",
                summary="Steam OK",
                data={"persona_name": "PoolSafePersona", "avatar_url": "https://example.com/a.jpg"},
            )
        }

    async def _fake_steam_bans(self, sids):
        observed_active_during_http.append(active_sessions)
        return {sids[0]: ProviderResult(provider="steam_bans", status="OK", summary="Clean", data={})}

    async def _fake_leetify(self, sid, include_matches=True):
        observed_active_during_http.append(active_sessions)
        return ProviderResult(provider="leetify", status="RATE_LIMITED", summary="429 throttled")

    async def _fake_cswatch(self, sid):
        observed_active_during_http.append(active_sessions)
        return ProviderResult(provider="cswatch", status="OK", summary="Clean" * 120, data={"profile_url": f"https://cswatch.gg/player/{sid}"})

    try:
        with (
            patch("app.providers.steam.SteamProvider.fetch_summaries", _fake_steam_sum),
            patch("app.providers.steam.SteamProvider.fetch_bans", _fake_steam_bans),
            patch("app.providers.external.LeetifyProvider.fetch_by_steam_id64", _fake_leetify),
            patch("app.providers.cswatch.CSWatchProvider.fetch_player", _fake_cswatch),
        ):
            with TestClient(app) as client:
                resp = client.post(f"/api/players/{created.id}/refresh?force=true")
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["profile"]["player"]["steam_persona_name"] == "PoolSafePersona"
                # Zero DB sessions were held open during ANY external HTTP await!
                assert observed_active_during_http, "Expected external provider hooks to execute"
                assert all(count == 0 for count in observed_active_during_http), (
                    f"DB session remained open during external HTTP call: {observed_active_during_http}"
                )
    finally:
        app.dependency_overrides.clear()
        with SessionLocal() as db:
            snaps = db.scalars(select(ProviderSnapshot).where(ProviderSnapshot.provider == "leetify")).all()
            assert snaps and snaps[-1].retry_eligible is True
            cw_sig = db.scalar(select(TrustSignal).where(TrustSignal.provider == "cswatch"))
            assert cw_sig is not None and len(cw_sig.summary) <= 400
        engine.dispose()


def test_list_rooms_and_build_player_inputs_batch_queries_no_n_plus_1():
    engine, SessionLocal = _isolated_session()
    try:
        with SessionLocal() as db:
            comm = player_service.get_or_create_default_community(db)
            pids: list[str] = []
            for idx in range(10):
                p = player_service.create_player(
                    db,
                    comm.id,
                    PlayerCreate(
                        display_name=f"BatchPlayer{idx}",
                        steam_id64=f"76561198000088{idx:03d}",
                        manual_rating=50 + idx,
                    ),
                )
                pids.append(p.id)

            for r_idx in range(3):
                rm = room_service.create_room(db, comm.id, title=f"BatchRoom {r_idx}")
                room_service.set_room_roster(db, comm.id, rm.id, pids)

            queries: list[str] = []

            def _count_query(_conn, _cursor, statement, _params, _context, _executemany):
                if statement.lstrip().upper().startswith("SELECT"):
                    queries.append(statement)

            event.listen(engine, "before_cursor_execute", _count_query)
            try:
                rooms = room_service.list_rooms(db, comm.id, viewer_is_admin=True)
                assert len(rooms) == 3
                list_q_count = len(queries)
                assert list_q_count <= 20, f"Expected batched list_rooms <= 20 SELECTs, got {list_q_count}"

                queries.clear()
                generated = room_service.generate_proposal(db, comm.id, rooms[0].id, seed=7)
                assert len(generated.proposals) >= 1
                gen_q_count = len(queries)
                assert gen_q_count <= 20, f"Expected batched generate_proposal <= 20 SELECTs, got {gen_q_count}"
            finally:
                event.remove(engine, "before_cursor_execute", _count_query)
    finally:
        engine.dispose()


def test_ops_health_rollback_and_engine_reporting():
    engine, SessionLocal = _isolated_session()
    try:
        with SessionLocal() as real_db:
            comm = player_service.get_or_create_default_community(real_db)

            class _FirstPingFailsProxy:
                def __init__(self, inner):
                    self._inner = inner
                    self._failed_once = False
                    self.rolled_back = False

                def execute(self, stmt, *args, **kwargs):
                    if not self._failed_once and "SELECT 1" in str(stmt):
                        self._failed_once = True
                        raise RuntimeError("transient connection failure")
                    return self._inner.execute(stmt, *args, **kwargs)

                def rollback(self):
                    self.rolled_back = True
                    return self._inner.rollback()

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            proxy = _FirstPingFailsProxy(real_db)
            health = ops_service.get_operational_overview(proxy, comm.id)  # type: ignore[arg-type]
            assert proxy.rolled_back is True
            assert health["database"]["status"] == "error"
            assert health["database"]["engine"] in ("sqlite", "postgresql")
    finally:
        engine.dispose()


def test_import_gsheet_url_host_validation():
    with pytest.raises(HTTPException) as exc1:
        import_service.build_gsheet_csv_export_url("http://docs.google.com/spreadsheets/d/abc123/edit")
    assert exc1.value.status_code == 422

    with pytest.raises(HTTPException) as exc2:
        import_service.build_gsheet_csv_export_url("https://evil.example/spreadsheets/d/abc123/edit")
    assert exc2.value.status_code == 422

    export_url, sheet_id = import_service.build_gsheet_csv_export_url(
        "https://docs.google.com/spreadsheets/d/abc-123_XYZ/edit?gid=42#gid=42"
    )
    assert sheet_id == "abc-123_XYZ"
    assert export_url == "https://docs.google.com/spreadsheets/d/abc-123_XYZ/export?format=csv&gid=42"


@pytest.mark.anyio
async def test_import_gsheet_rejects_unexpected_redirect_and_oversize_stream():
    import httpx

    def _redirect_evil(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data"}, request=request)

    with pytest.raises(HTTPException) as exc_redir:
        await import_service.fetch_google_sheet_csv(
            "https://docs.google.com/spreadsheets/d/abc123/edit",
            transport=httpx.MockTransport(_redirect_evil),
        )
    assert exc_redir.value.status_code == 422

    def _oversize_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/csv"},
            content=b"a" * (import_service.MAX_IMPORT_BYTES + 64),
            request=request,
        )

    with pytest.raises(HTTPException) as exc_size:
        await import_service.fetch_google_sheet_csv(
            "https://docs.google.com/spreadsheets/d/abc123/edit",
            transport=httpx.MockTransport(_oversize_handler),
        )
    assert exc_size.value.status_code == 413
