from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, get_session_factory
from app.models import DemoUpload
from app.services import auth_service, community_service
from app.services import demo_ingest_service as demo_service

router = APIRouter(prefix="/api/demos", tags=["demos"])


def _get_demo(db: Session, community_id: str, demo_id: str) -> DemoUpload:
    upload = db.scalar(select(DemoUpload).where(DemoUpload.id == demo_id, DemoUpload.community_id == community_id))
    if not upload:
        raise HTTPException(status_code=404, detail="Demo not found.")
    return upload


def _community(db: Session, request: Request, principal, *, admin: bool = False):
    comm, _role = community_service.resolve_community_context(
        db, principal, request.headers.get("X-Community-Id"), require_admin=admin
    )
    return comm


@router.get("")
def list_demos(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = _community(db, request, member)
    rows = db.scalars(
        select(DemoUpload).where(DemoUpload.community_id == comm.id).order_by(DemoUpload.created_at.desc()).limit(100)
    ).all()
    return [demo_service.to_demo_out(r) for r in rows]


@router.get("/{demo_id}")
def get_demo(
    demo_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = _community(db, request, member)
    return demo_service.to_demo_out(_get_demo(db, comm.id, demo_id), include_players=True)


@router.post("", status_code=202)
async def upload_demo(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    room_id: str | None = Form(default=None),
    admin: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
    session_factory=Depends(get_session_factory),
):
    """Manual upload of a .dem (.dem.bz2, or .zip with one .dem). Parsing runs in the background."""
    comm = _community(db, request, admin, admin=True)
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"demo_ingest:{admin.id}"),
        max_calls=12,
        window_seconds=300,
        detail="Too many demo uploads in 5 minutes. Wait briefly before retrying.",
    )
    upload = await demo_service.store_upload_file(
        db, comm.id, file, source="manual_upload", uploaded_by=admin.username, room_id=room_id or None
    )
    background.add_task(demo_service.parse_demo_job, session_factory, upload.id)
    return demo_service.to_demo_out(upload)


@router.post("/matchzy", status_code=202)
async def matchzy_upload(
    request: Request,
    background: BackgroundTasks,
    x_stackforge_upload_token: str | None = Header(default=None),
    matchzy_filename: str | None = Header(default=None, alias="MatchZy-FileName"),
    matchzy_match_id: str | None = Header(default=None, alias="MatchZy-MatchId"),
    token: str | None = Query(default=None, description="Fallback when the server cannot send custom headers."),
    community_id: str | None = Query(default=None, description="Target community (default community if omitted)."),
    db: Session = Depends(get_db),
    session_factory=Depends(get_session_factory),
):
    """Endpoint for MatchZy's end-of-map demo upload (``matchzy_demo_upload_url``).

    MatchZy POSTs the raw demo body with MatchZy-FileName / MatchZy-MatchId headers but no auth,
    so a shared secret (STACKFORGE_DEMO_UPLOAD_TOKEN) is required, preferably as the
    X-StackForge-Upload-Token header.
    """
    demo_service.verify_upload_token(x_stackforge_upload_token or token)
    comm, _role = community_service.resolve_community_context(db, None, community_id)
    upload = await demo_service.store_raw_body(
        db,
        comm.id,
        request.stream(),
        filename=matchzy_filename or f"matchzy-{matchzy_match_id or 'unknown'}.dem",
        source="matchzy",
        uploaded_by="MatchZy",
        external_match_id=matchzy_match_id,
    )
    background.add_task(demo_service.parse_demo_job, session_factory, upload.id)
    return {"id": upload.id, "status": upload.status}


@router.post("/{demo_id}/reparse", status_code=202)
def reparse_demo(
    demo_id: str,
    request: Request,
    background: BackgroundTasks,
    admin: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
    session_factory=Depends(get_session_factory),
):
    comm = _community(db, request, admin, admin=True)
    upload = _get_demo(db, comm.id, demo_id)
    upload.status = "PENDING"
    upload.error = None
    db.commit()
    background.add_task(demo_service.parse_demo_job, session_factory, upload.id)
    return demo_service.to_demo_out(upload)


@router.delete("/{demo_id}", status_code=204)
def delete_demo(
    demo_id: str,
    request: Request,
    admin: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm = _community(db, request, admin, admin=True)
    demo_service.delete_demo(db, _get_demo(db, comm.id, demo_id))
