from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.database import get_db, request_db_session
from app.schemas import (
    AvailabilityUpdate,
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
from app.services import auth_service, community_service, intelligence_service, player_service

router = APIRouter(prefix="/api/players", tags=["players"])


@router.get("", response_model=list[PlayerOut])
def list_players(
    request: Request,
    q: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
    sort_by: str = Query(default="strength"),
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return player_service.list_players(
        db,
        comm.id,
        query=q,
        include_archived=include_archived,
        sort_by=sort_by,
        viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES),
    )


@router.get("/rankings", response_model=list[PlayerOut])
def player_rankings(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return player_service.list_players(
        db, comm.id, sort_by="strength", viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.post("", response_model=PlayerOut, status_code=201)
async def create_player(
    payload: PlayerCreate,
    request: Request,
    auto_refresh: bool = Query(default=False),
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    if auto_refresh:
        auth_service.check_rate_limit(
            auth_service._client_key(request, f"player_create_refresh:{member.id}"),
            max_calls=30,
            window_seconds=60,
            detail="Too many auto-refresh player creations. Wait briefly before retrying.",
        )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await player_service.create_player_with_resolution(
        None,
        comm_id,
        payload,
        auto_refresh=auto_refresh,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/refresh-all")
async def refresh_all(
    request: Request,
    force: bool = Query(default=False),
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"refresh_all:{member.id}"),
        max_calls=10,
        window_seconds=60,
        detail="Too many bulk refresh requests. Wait a moment before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await player_service.refresh_all_players(
        None,
        comm_id,
        force=force,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/{player_id}/archive", response_model=PlayerOut)
def archive_player(
    player_id: str,
    request: Request,
    archived: bool = Query(default=True),
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return player_service.archive_player(db, comm.id, player_id, archived=archived)


@router.get("/compare", response_model=PlayerCompareOut)
def compare_players(
    request: Request,
    a: str = Query(...),
    b: str = Query(...),
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return player_service.compare_players(
        db, comm.id, a, b, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.get("/{player_id}/profile", response_model=PlayerProfileOut)
def get_player_profile(
    player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return player_service.get_player_profile(
        db, comm.id, player_id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.get("/{player_id}/intelligence")
def get_player_intelligence(
    player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    viewer_is_admin = eff_role in auth_service.ADMIN_ROLES
    map_intel = intelligence_service.compute_player_map_intelligence(
        db, comm.id, player_id, viewer_is_admin=viewer_is_admin
    )
    if map_intel.get("restricted"):
        return {**map_intel, "chemistry": []}
    chem = intelligence_service.compute_community_chemistry(
        db, comm.id, player_id_filter=player_id, viewer_is_admin=viewer_is_admin
    )
    return {**map_intel, "chemistry": chem["pairs"][:10]}


@router.post("/{player_id}/refresh", response_model=RefreshProfileResponse)
async def refresh_player_profile(
    player_id: str,
    request: Request,
    force: bool = Query(default=False),
    provider: str | None = Query(default=None),
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"refresh_player:{member.id}"),
        max_calls=45,
        window_seconds=60,
        detail="Too many refresh requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await player_service.refresh_player_profile(
        None,
        comm_id,
        player_id,
        force=force,
        provider=provider,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/{player_id}/stats", response_model=PlayerProfileOut, status_code=201)
def add_stat_snapshot(
    player_id: str,
    payload: StatSnapshotCreate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return player_service.add_stat_snapshot(db, comm.id, player_id, payload)


@router.patch("/{player_id}/card-settings", response_model=PlayerProfileOut)
def update_card_settings(
    player_id: str,
    payload: PlayerCardSettingsUpdate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return player_service.update_card_settings(db, comm.id, player_id, payload)


@router.patch("/{player_id}/availability", response_model=PlayerOut)
def update_availability(
    player_id: str,
    payload: AvailabilityUpdate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return player_service.update_player_availability(
        db,
        comm.id,
        player_id,
        payload,
        viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES),
        viewer_steam_id64=member.linked_steam_id64,
    )


@router.patch("/{player_id}", response_model=PlayerOut)
def update_player(
    player_id: str,
    payload: PlayerUpdate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return player_service.update_player(db, comm.id, player_id, payload)


@router.delete("/{player_id}", status_code=204)
def delete_player(
    player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    player_service.delete_player(db, comm.id, player_id)


@router.post("/bulk-import", response_model=BulkImportResponse)
async def bulk_import(
    payload: BulkImportRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"bulk_import:{member.id}"),
        max_calls=15,
        window_seconds=60,
        detail="Too many bulk import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await player_service.bulk_import_players(
        None,
        comm_id,
        payload,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/seed-demo", response_model=list[PlayerOut])
def seed_demo(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return player_service.seed_demo_players(db, comm.id)


@router.post("/{player_id}/preflight", response_model=list[PlayerOut])
async def preflight_single(
    player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"preflight_single:{member.id}"),
        max_calls=30,
        window_seconds=60,
        detail="Too many preflight requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await player_service.run_preflight_for_players(
        None,
        comm_id,
        [player_id],
        session_factory=lambda: request_db_session(request),
    )
