from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db, request_db_session
from app.schemas import (
    AdoptAlternativeRequest,
    FeedbackCreate,
    FeedbackResolve,
    FinalizeRequest,
    GenerateRequest,
    LockPlayerRequest,
    MatchResultCreate,
    MatchRoomCreate,
    MatchRoomOut,
    PairConstraintCreate,
    PlayerOut,
    RoomRosterUpdate,
    RoomSlotReplace,
    SwapCommitRequest,
    SwapPreviewRequest,
    SwapPreviewResponse,
)
from app.services import (
    auth_service,
    community_service,
    intelligence_service,
    match_result_service,
    outcome_rating,
    player_service,
    room_service,
)

router = APIRouter(prefix="/api", tags=["rooms"])


@router.get("/rooms", response_model=list[MatchRoomOut])
def list_rooms(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return room_service.list_rooms(db, comm.id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES))


@router.post("/rooms", response_model=MatchRoomOut, status_code=201)
def create_room(
    payload: MatchRoomCreate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.create_room(db, comm.id, payload.title)


@router.get("/rooms/{room_id}", response_model=MatchRoomOut)
def get_room(
    room_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return room_service.get_room(db, comm.id, room_id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES))


@router.put("/rooms/{room_id}/roster", response_model=MatchRoomOut)
def set_roster(
    room_id: str,
    payload: RoomRosterUpdate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.set_room_roster(db, comm.id, room_id, payload.community_player_ids)


@router.post("/rooms/{room_id}/replace-player", response_model=MatchRoomOut)
def replace_player(
    room_id: str,
    payload: RoomSlotReplace,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.replace_room_player(db, comm.id, room_id, payload.remove_player_id, payload.add_player_id)


@router.put("/rooms/{room_id}/players/{player_id}/lock", response_model=MatchRoomOut)
def lock_player(
    room_id: str,
    player_id: str,
    payload: LockPlayerRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.set_player_lock(db, comm.id, room_id, player_id, payload.locked_team)


@router.post("/rooms/{room_id}/constraints", response_model=MatchRoomOut)
def add_constraint(
    room_id: str,
    payload: PairConstraintCreate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.add_pair_constraint(db, comm.id, room_id, payload)


@router.delete("/rooms/{room_id}/constraints/{constraint_id}", response_model=MatchRoomOut)
def remove_constraint(
    room_id: str,
    constraint_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.remove_pair_constraint(db, comm.id, room_id, constraint_id)


@router.post("/rooms/{room_id}/preflight", response_model=list[PlayerOut])
async def run_room_preflight(
    room_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"room_preflight:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many preflight requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0]
        room = room_service.get_room(db, comm.id, room_id)
        comm_id = comm.id
        ids = [entry.player.id for entry in room.roster]
    return await player_service.run_preflight_for_players(
        None,
        comm_id,
        ids,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/rooms/{room_id}/generate", response_model=MatchRoomOut)
def generate_teams(
    room_id: str,
    payload: GenerateRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"room_generate:{member.id}"),
        max_calls=40,
        window_seconds=60,
        detail="Too many team generation requests. Wait briefly before retrying.",
    )
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.generate_proposal(
        db, comm.id, room_id, seed=payload.seed, is_regenerate=False, force_cycle=payload.force_cycle
    )


@router.post("/rooms/{room_id}/regenerate", response_model=MatchRoomOut)
def regenerate_teams(
    room_id: str,
    payload: GenerateRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"room_generate:{member.id}"),
        max_calls=40,
        window_seconds=60,
        detail="Too many team regeneration requests. Wait briefly before retrying.",
    )
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.generate_proposal(
        db, comm.id, room_id, seed=payload.seed, is_regenerate=True, force_cycle=payload.force_cycle
    )


@router.post("/rooms/{room_id}/swap-preview", response_model=SwapPreviewResponse)
def swap_preview(
    room_id: str,
    payload: SwapPreviewRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = community_service.resolve_active_community(db, member, request.headers.get("X-Community-Id"))
    return room_service.preview_swap(db, comm.id, room_id, payload)


@router.post("/rooms/{room_id}/swap", response_model=MatchRoomOut)
def commit_swap(
    room_id: str,
    payload: SwapCommitRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.commit_swap(db, comm.id, room_id, payload)


@router.post("/rooms/{room_id}/proposals/{generation_id}/adopt-alternative", response_model=MatchRoomOut)
def adopt_alternative(
    room_id: str,
    generation_id: str,
    payload: AdoptAlternativeRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
) -> MatchRoomOut:
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.adopt_alternative(db, comm.id, room_id, generation_id, payload.partition_key)


@router.post("/rooms/{room_id}/proposals/{generation_id}/restore", response_model=MatchRoomOut)
def restore_proposal(
    room_id: str,
    generation_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.restore_proposal(db, comm.id, room_id, generation_id)


@router.post("/rooms/{room_id}/proposals/{generation_id}/feedback", response_model=MatchRoomOut)
def add_feedback(
    room_id: str,
    generation_id: str,
    payload: FeedbackCreate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"feedback_add:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many feedback requests. Wait briefly before retrying.",
    )
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return room_service.add_feedback(
        db, comm.id, room_id, generation_id, payload, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.post("/rooms/{room_id}/feedback/{feedback_id}/resolve", response_model=MatchRoomOut)
def resolve_feedback(
    room_id: str,
    feedback_id: str,
    payload: FeedbackResolve,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.resolve_feedback(db, comm.id, room_id, feedback_id, payload)


@router.post("/rooms/{room_id}/finalize", response_model=MatchRoomOut)
def finalize_room(
    room_id: str,
    payload: FinalizeRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.finalize_room(db, comm.id, room_id, payload)


@router.post("/rooms/{room_id}/reopen", response_model=MatchRoomOut)
def reopen_room(
    room_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return room_service.reopen_room(db, comm.id, room_id)


@router.post("/rooms/{room_id}/played", response_model=MatchRoomOut)
def mark_played(
    room_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    match_result_service.mark_room_played(db, comm.id, room_id)
    return room_service.get_room(db, comm.id, room_id)


@router.post("/rooms/{room_id}/result", response_model=MatchRoomOut, status_code=201)
def record_result(
    room_id: str,
    payload: MatchResultCreate,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    match_result_service.record_match_result(db, comm.id, room_id, payload)
    return room_service.get_room(db, comm.id, room_id)


class VoidResultRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=300)


class MatchPlayerStatInput(BaseModel):
    community_player_id: str
    kills: int = Field(..., ge=0, le=100)
    deaths: int = Field(..., ge=0, le=100)
    assists: int = Field(default=0, ge=0, le=100)
    adr: float | None = Field(default=None, ge=0.0, le=300.0)
    hs_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    clutch_wins: int = Field(default=0, ge=0, le=30)
    multi_kills: int = Field(default=0, ge=0, le=30)


class MatchPlayerStatsSubmit(BaseModel):
    source: str = Field(default="manual_scoreboard", max_length=40)
    player_stats: list[MatchPlayerStatInput] = Field(..., min_length=1, max_length=10)


class EloAdjustRequest(BaseModel):
    community_player_id: str
    delta: float = Field(..., ge=-200.0, le=200.0)
    reason: str = Field(..., min_length=3, max_length=300)


@router.post("/rooms/{room_id}/result/void")
def void_result(
    room_id: str,
    payload: VoidResultRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return match_result_service.void_match_result(db, comm.id, room_id, payload.reason, actor=member.username)


@router.post("/rooms/{room_id}/player-stats")
def submit_match_player_stats(
    room_id: str,
    payload: MatchPlayerStatsSubmit,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return match_result_service.record_match_player_stats(
        db,
        comm.id,
        room_id,
        [item.model_dump() for item in payload.player_stats],
        actor=member.username,
        source=payload.source,
    )


@router.post("/community/elo/adjust")
def adjust_community_elo(
    payload: EloAdjustRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"elo_adjust:{member.id}"),
        max_calls=30,
        window_seconds=60,
        detail="Too many Elo adjustment requests. Wait briefly before retrying.",
    )
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return match_result_service.record_moderator_elo_adjustment(
        db, comm.id, payload.community_player_id, payload.delta, payload.reason, actor=member.username
    )


@router.get("/community/chemistry")
def community_chemistry(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return intelligence_service.compute_community_chemistry(
        db, comm.id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.get("/community/matches")
def community_matches(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return match_result_service.get_community_matches(
        db, comm.id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.get("/standings/community")
def community_standings(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return match_result_service.get_community_standings(
        db, comm.id, viewer_is_admin=(eff_role in auth_service.ADMIN_ROLES)
    )


@router.get("/ratings")
def outcome_ratings(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    """OpenSkill outcome ratings replayed from recorded results, plus an honest backtest."""
    comm, _role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return outcome_rating.leaderboard(db, comm.id)


@router.get("/ratings/players/{community_player_id}")
def outcome_rating_history(
    community_player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return outcome_rating.player_history(db, comm.id, community_player_id)


@router.get("/lineups/{share_slug}")
def get_shared_lineup(share_slug: str, db: Session = Depends(get_db)):
    return room_service.get_shared_lineup(db, share_slug)
