from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import auth_service, community_service, growth_service

router = APIRouter(prefix="/api", tags=["growth"])


class CommendationRequest(BaseModel):
    to_community_player_id: str = Field(..., min_length=1, max_length=36)
    tag: str = Field(..., min_length=1, max_length=32)


def _ctx(db: Session, request: Request, principal):
    return community_service.resolve_community_context(db, principal, request.headers.get("X-Community-Id"))


@router.get("/growth/players/{community_player_id}")
def growth_report(
    community_player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = _ctx(db, request, member)
    return growth_service.growth_report(db, comm.id, community_player_id)


@router.post("/growth/players/{community_player_id}/plan", status_code=201)
def create_plan(
    community_player_id: str,
    request: Request,
    principal: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, role = _ctx(db, request, principal)
    return growth_service.create_plan(db, comm.id, community_player_id, principal, community_role=role)


@router.post("/growth/plans/{plan_id}/complete")
def complete_plan(
    plan_id: str,
    request: Request,
    principal: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, role = _ctx(db, request, principal)
    return growth_service.close_plan(db, comm.id, plan_id, principal, community_role=role)


@router.post("/rooms/{room_id}/commendations", status_code=201)
def commend(
    room_id: str,
    payload: CommendationRequest,
    request: Request,
    principal: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = _ctx(db, request, principal)
    return growth_service.add_commendation(db, comm.id, room_id, payload.to_community_player_id, payload.tag, principal)
