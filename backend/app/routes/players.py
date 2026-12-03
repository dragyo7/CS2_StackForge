from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import (
    BulkImportRequest,
    BulkImportResponse,
    PlayerCardSettingsUpdate,
    PlayerCompareOut,
    PlayerCreate,
    PlayerOut,
    PlayerProfileOut,
    PlayerUpdate,
    RefreshProfileResponse,
    StatSnapshotCreate,
)
from app.services import auth_service, player_service

router = APIRouter(prefix="/api/players", tags=["players"])


@router.get("", response_model=list[PlayerOut])
def list_players(
    q: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
    sort_by: str = Query(default="strength"),
    _member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.list_players(db, comm.id, query=q, include_archived=include_archived, sort_by=sort_by)


@router.get("/rankings", response_model=list[PlayerOut])
def player_rankings(
    _member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.list_players(db, comm.id, sort_by="strength")


@router.post("", response_model=PlayerOut, status_code=201)
async def create_player(
    payload: PlayerCreate,
    auto_refresh: bool = Query(default=False),
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return await player_service.create_player_with_resolution(
        db, comm.id, payload, auto_refresh=auto_refresh
    )


@router.post("/refresh-all")
async def refresh_all(
    request: Request,
    force: bool = Query(default=False),
    admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"refresh_all:{admin.id}"),
        max_calls=10,
        window_seconds=60,
        detail="Too many bulk refresh requests. Wait a moment before retrying.",
    )
    comm = player_service.get_or_create_default_community(db)
    return await player_service.refresh_all_players(db, comm.id, force=force)


@router.post("/{player_id}/archive", response_model=PlayerOut)
def archive_player(
    player_id: str,
    archived: bool = Query(default=True),
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.archive_player(db, comm.id, player_id, archived=archived)


@router.get("/compare", response_model=PlayerCompareOut)
def compare_players(
    a: str = Query(...),
    b: str = Query(...),
    _member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.compare_players(db, comm.id, a, b)


@router.get("/{player_id}/profile", response_model=PlayerProfileOut)
def get_player_profile(
    player_id: str,
    _member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.get_player_profile(db, comm.id, player_id)


@router.post("/{player_id}/refresh", response_model=RefreshProfileResponse)
async def refresh_player_profile(
    player_id: str,
    request: Request,
    force: bool = Query(default=False),
    provider: str | None = Query(default=None),
    admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"refresh_player:{admin.id}"),
        max_calls=45,
        window_seconds=60,
        detail="Too many refresh requests. Wait briefly before retrying.",
    )
    comm = player_service.get_or_create_default_community(db)
    return await player_service.refresh_player_profile(db, comm.id, player_id, force=force, provider=provider)


@router.post("/{player_id}/stats", response_model=PlayerProfileOut, status_code=201)
def add_stat_snapshot(
    player_id: str,
    payload: StatSnapshotCreate,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.add_stat_snapshot(db, comm.id, player_id, payload)


@router.patch("/{player_id}/card-settings", response_model=PlayerProfileOut)
def update_card_settings(
    player_id: str,
    payload: PlayerCardSettingsUpdate,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.update_card_settings(db, comm.id, player_id, payload)


@router.patch("/{player_id}", response_model=PlayerOut)
def update_player(
    player_id: str,
    payload: PlayerUpdate,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.update_player(db, comm.id, player_id, payload)


@router.delete("/{player_id}", status_code=204)
def delete_player(
    player_id: str,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    player_service.delete_player(db, comm.id, player_id)


@router.post("/bulk-import", response_model=BulkImportResponse)
async def bulk_import(
    payload: BulkImportRequest,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return await player_service.bulk_import_players(db, comm.id, payload)


@router.post("/seed-demo", response_model=list[PlayerOut])
def seed_demo(
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return player_service.seed_demo_players(db, comm.id)


@router.post("/{player_id}/preflight", response_model=list[PlayerOut])
async def preflight_single(
    player_id: str,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
    db: Session = Depends(get_db),
):
    comm = player_service.get_or_create_default_community(db)
    return await player_service.run_preflight_for_players(db, comm.id, [player_id])
