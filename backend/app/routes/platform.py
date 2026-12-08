from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload
from starlette.concurrency import run_in_threadpool

from app.config import is_auth_required, resolve_runtime_mode
from app.database import get_db, request_db_session
from app.models import CommunityPlayer, SpreadsheetImport, WatchlistEntry
from app.services import (
    auth_service,
    community_service,
    demo_service,
    identity_resolver,
    import_service,
    metric_registry,
    ops_service,
    scheduler,
    secrets_service,
    telemetry_service,
    trust_service,
)

router = APIRouter(prefix="/api", tags=["platform"])


# ---------------------------------------------------------------------------
# Auth foundation (PBKDF2-HMAC-SHA256 + Bearer session tokens)
# ---------------------------------------------------------------------------

class SignupRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    username: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)
    invite_code: str | None = Field(default=None, max_length=64)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(..., min_length=1, max_length=128)


class RoleUpdateRequest(BaseModel):
    role: str = Field(..., pattern="^(OWNER|ADMIN|MEMBER|HOST|MODERATOR|owner|admin|member|host|moderator)$")


class LinkSteamRequest(BaseModel):
    steam_input: str | None = Field(default=None, max_length=500)


@router.post("/auth/signup")
def signup(payload: SignupRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    auth_service.check_rate_limit(
        auth_service._client_key(request, "auth_signup"),
        max_calls=8,
        window_seconds=300,
        detail="Too many signup requests. Please wait before trying again.",
    )
    user, token = auth_service.signup_user(
        db,
        payload.email,
        payload.username,
        payload.password,
        invite_code=payload.invite_code,
    )
    csrf_token = auth_service.issue_auth_cookies(response, token, request)
    return {
        "token": token,
        "csrf_token": csrf_token,
        "user": {
            "id": user.id,
            "email": user.email,
            "username": user.username,
            "role": user.role,
            "linked_steam_id64": user.linked_steam_id64,
        },
    }


@router.post("/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    auth_service.check_rate_limit(
        auth_service._client_key(request, "auth_login"),
        max_calls=20,
        window_seconds=300,
        detail="Too many login attempts from this client. Try again in 5 minutes.",
    )
    client_ip = auth_service.extract_client_ip(request)

    def _do_login():
        with request_db_session(request) as db:
            user, token = auth_service.login_user(db, payload.email, payload.password, client_ip=client_ip)
            return (
                {
                    "id": user.id,
                    "email": user.email,
                    "username": user.username,
                    "role": user.role,
                    "linked_steam_id64": user.linked_steam_id64,
                },
                token,
            )

    user_data, token = await run_in_threadpool(_do_login)
    csrf_token = auth_service.issue_auth_cookies(response, token, request)
    stale_refresh_scheduled = await scheduler.schedule_stale_refresh_for_login_async(user_data["linked_steam_id64"])
    return {
        "token": token,
        "csrf_token": csrf_token,
        "stale_refresh_scheduled": stale_refresh_scheduled,
        "user": user_data,
    }


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    token, src = auth_service.extract_session_token(request=request, authorization=authorization)
    if src == "cookie" and token:
        auth_service._enforce_csrf_if_cookie(request, src)
    auth_service.logout_token(db, token)
    auth_service.clear_auth_cookies(response, request)
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request, response: Response, authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    user = auth_service.get_optional_user(db, authorization=authorization, request=request)
    runtime_mode = resolve_runtime_mode()
    req_auth = is_auth_required()
    bootstrap_needed = not auth_service.has_any_user(db)
    if not user:
        if request.cookies.get(auth_service.SESSION_COOKIE_NAME) or request.cookies.get(auth_service.CSRF_COOKIE_NAME):
            auth_service.clear_auth_cookies(response, request)
        return {
            "authenticated": False,
            "mode": "auth_required" if req_auth else "local_dev_host",
            "runtime_mode": runtime_mode,
            "require_auth": req_auth,
            "bootstrap_needed": bootstrap_needed,
            "user": None,
        }
    return {
        "authenticated": True,
        "mode": "authenticated",
        "runtime_mode": runtime_mode,
        "require_auth": req_auth,
        "bootstrap_needed": bootstrap_needed,
        "user": {
            "id": user.id,
            "email": user.email,
            "username": user.username,
            "role": user.role,
            "linked_steam_id64": user.linked_steam_id64,
        },
    }


@router.get("/auth/users")
def list_users(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return {"users": auth_service.list_users_for_community(db, comm.id)}


@router.patch("/auth/users/{user_id}/role")
def update_role(
    user_id: str,
    payload: RoleUpdateRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    updated = auth_service.update_community_member_role(
        db,
        comm.id,
        user_id,
        payload.role,
        actor=member,
        actor_effective_role=eff_role,
    )
    return {
        "id": updated["id"],
        "email": updated["email"],
        "username": updated["username"],
        "role": updated["role"],
    }


@router.patch("/auth/me/steam")
def link_my_steam(
    payload: LinkSteamRequest,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    sid = auth_service.link_own_steam(db, member, payload.steam_input)
    return {"linked_steam_id64": sid}


class SteamOpenIDVerifyRequest(BaseModel):
    openid_params: dict[str, str]


@router.post("/auth/me/steam/openid-verify")
async def verify_my_steam_openid(
    payload: SteamOpenIDVerifyRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"steam_openid:{member.id}"),
        max_calls=10,
        window_seconds=300,
        detail="Too many Steam OpenID verification attempts. Wait before retrying.",
    )
    with request_db_session(request) as db:
        sid = await auth_service.verify_and_link_steam_openid(db, member, payload.openid_params)
    return {"linked_steam_id64": sid, "verified": True}


@router.put("/auth/users/{user_id}/steam")
def admin_link_member_steam(
    user_id: str,
    payload: LinkSteamRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return auth_service.admin_link_user_steam(db, comm.id, user_id, payload.steam_input)


# ---------------------------------------------------------------------------
# Private Communities, Membership & Invitations
# ---------------------------------------------------------------------------


class CommunityCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    visibility: str = Field(default="PRIVATE", pattern="^(PRIVATE|INVITE_ONLY|private|invite_only)$")


class CommunityUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    visibility: str | None = Field(default=None, pattern="^(PRIVATE|INVITE_ONLY|private|invite_only)$")


class InviteCreateRequest(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    target_role: str = Field(default="MEMBER", pattern="^(OWNER|ADMIN|MEMBER|HOST|MODERATOR|owner|admin|member|host|moderator)$")
    max_uses: int = Field(default=10, ge=1, le=100)
    expires_in_hours: int | None = Field(default=168, ge=1, le=8760)


@router.get("/communities")
def list_communities(
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    return {"communities": community_service.list_communities_for_principal(db, member)}


@router.post("/communities", status_code=201)
def create_community(
    payload: CommunityCreateRequest,
    admin: auth_service.Principal = Depends(auth_service.require_platform_admin),
    db: Session = Depends(get_db),
):
    return community_service.create_community(
        db,
        admin,
        payload.name,
        description=payload.description,
        visibility=payload.visibility,
    )


@router.get("/community/overview")
def community_overview(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, eff_role = community_service.resolve_community_context(db, member, request.headers.get("X-Community-Id"))
    return community_service.get_community_overview(db, comm, member, effective_role=eff_role)


@router.patch("/community/current")
def update_current_community(
    payload: CommunityUpdateRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    updated = community_service.update_community_settings(
        db,
        comm.id,
        name=payload.name,
        description=payload.description,
        visibility=payload.visibility,
    )
    return {
        "id": updated.id,
        "name": updated.name,
        "slug": updated.slug,
        "visibility": updated.visibility,
        "description": updated.description,
    }


@router.post("/community/invites", status_code=201)
def create_community_invite(
    payload: InviteCreateRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"invites:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many invite creations. Wait briefly before retrying.",
    )
    comm, eff_role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return community_service.create_invite(
        db,
        comm.id,
        member,
        actor_effective_role=eff_role,
        label=payload.label,
        target_role=payload.target_role,
        max_uses=payload.max_uses,
        expires_in_hours=payload.expires_in_hours,
    )


@router.delete("/community/invites/{invite_id}")
def revoke_community_invite(
    invite_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return community_service.revoke_invite(db, comm.id, invite_id)


@router.post("/community/invites/{invite_code}/accept")
def accept_community_invite(
    invite_code: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"invites_accept:{member.id}"),
        max_calls=15,
        window_seconds=300,
        detail="Too many invite redemption attempts. Wait before trying again.",
    )
    if member.is_local_dev_bypass:
        raise HTTPException(status_code=400, detail="Sign in with a user account to redeem an invite.")
    from app.models import User

    user = db.scalar(select(User).where(User.id == member.id, User.is_active.is_(True)))
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return community_service.redeem_invite_for_user(db, invite_code, user)


# ---------------------------------------------------------------------------
# Universal Identity Resolution
# ---------------------------------------------------------------------------

class ResolveIdentityRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    discover_providers: bool = True


class ConfirmIdentityLinkRequest(BaseModel):
    community_player_id: str
    provider: str
    external_id: str
    profile_url: str | None = None
    steam_id64: str | None = None


@router.post("/identity/resolve")
async def resolve_identity(
    payload: ResolveIdentityRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"identity_resolve:{member.id}"),
        max_calls=25,
        window_seconds=60,
        detail="Too many identity resolution requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await identity_resolver.resolve_identifier(
        None,
        comm_id,
        payload.query,
        discover_providers=payload.discover_providers,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/identity/confirm")
def confirm_identity(
    payload: ConfirmIdentityLinkRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    safe_profile_url = (
        trust_service.sanitize_safe_http_url(payload.profile_url) if payload.profile_url else None
    )
    return identity_resolver.confirm_identity_link(
        db,
        comm.id,
        community_player_id=payload.community_player_id,
        provider=payload.provider,
        external_id=payload.external_id,
        profile_url=safe_profile_url,
        steam_id64=payload.steam_id64,
    )


# ---------------------------------------------------------------------------
# Google Sheets / CSV / XLSX Import & Read-Only Sync
# ---------------------------------------------------------------------------

class GoogleSheetRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=500)
    mapping_override: dict[str, str | None] | None = None
    overwrite_manual: bool = False
    default_rating: float = Field(default=55.0, ge=1.0, le=100.0)


@router.post("/imports/google-sheet/preview")
async def preview_google_sheet(
    payload: GoogleSheetRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"imports:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many spreadsheet import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    csv_text, export_url = await import_service.fetch_google_sheet_csv(payload.url)
    headers, rows = import_service.parse_csv_bytes(csv_text.encode("utf-8"))
    with request_db_session(request) as db:
        preview = import_service.preview_spreadsheet(
            db,
            comm_id,
            headers=headers,
            rows=rows,
            mapping_override=payload.mapping_override,
            default_rating=payload.default_rating,
        )
    preview["source_url"] = payload.url
    preview["export_url"] = export_url
    return preview


@router.post("/imports/google-sheet/commit")
async def commit_google_sheet(
    payload: GoogleSheetRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"imports:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many spreadsheet import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    csv_text, _ = await import_service.fetch_google_sheet_csv(payload.url)
    headers, rows = import_service.parse_csv_bytes(csv_text.encode("utf-8"))
    with request_db_session(request) as db:
        return import_service.commit_spreadsheet_import(
            db,
            comm_id,
            source_type="GOOGLE_SHEET",
            source_label="Google Sheet",
            source_url=payload.url,
            headers=headers,
            rows=rows,
            mapping_override=payload.mapping_override,
            overwrite_manual=payload.overwrite_manual,
            default_rating=payload.default_rating,
        )


@router.post("/imports/file/preview")
async def preview_file_import(
    request: Request,
    file: UploadFile = File(...),
    mapping_json: str | None = Form(default=None),
    default_rating: float = Form(default=55.0),
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"imports:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many spreadsheet import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    raw = await file.read()
    if len(raw) > import_service.MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded spreadsheet exceeds the 5 MB size limit.")
    fname = (file.filename or "").lower()
    if fname.endswith(".xlsx"):
        headers, rows = import_service.parse_xlsx_bytes(raw)
    elif fname.endswith(".csv"):
        headers, rows = import_service.parse_csv_bytes(raw)
    else:
        raise HTTPException(status_code=422, detail="Unsupported file type. Upload a .csv or .xlsx file.")
    try:
        mapping = json.loads(mapping_json) if mapping_json else None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="Invalid mapping_json JSON payload.") from exc
    with request_db_session(request) as db:
        return import_service.preview_spreadsheet(
            db, comm_id, headers=headers, rows=rows, mapping_override=mapping, default_rating=default_rating
        )


@router.post("/imports/file/commit")
async def commit_file_import(
    request: Request,
    file: UploadFile = File(...),
    mapping_json: str | None = Form(default=None),
    overwrite_manual: bool = Form(default=False),
    default_rating: float = Form(default=55.0),
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"imports:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many spreadsheet import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    raw = await file.read()
    if len(raw) > import_service.MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded spreadsheet exceeds the 5 MB size limit.")
    fname = (file.filename or "upload.csv").lower()
    if fname.endswith(".xlsx"):
        headers, rows = import_service.parse_xlsx_bytes(raw)
        stype = "XLSX"
    elif fname.endswith(".csv"):
        headers, rows = import_service.parse_csv_bytes(raw)
        stype = "CSV"
    else:
        raise HTTPException(status_code=422, detail="Unsupported file type. Upload a .csv or .xlsx file.")
    try:
        mapping = json.loads(mapping_json) if mapping_json else None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="Invalid mapping_json JSON payload.") from exc
    with request_db_session(request) as db:
        return import_service.commit_spreadsheet_import(
            db,
            comm_id,
            source_type=stype,
            source_label=file.filename or stype,
            source_url=None,
            headers=headers,
            rows=rows,
            mapping_override=mapping,
            overwrite_manual=overwrite_manual,
            default_rating=default_rating,
        )


@router.get("/imports/history")
def import_history(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return import_service.list_import_history(db, comm.id)


@router.post("/imports/{import_id}/sync")
async def sync_import(
    import_id: str,
    request: Request,
    overwrite_manual: bool = False,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"imports:{member.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many spreadsheet import requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm, _role = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )
        job = db.scalar(
            select(SpreadsheetImport).where(
                SpreadsheetImport.id == import_id, SpreadsheetImport.community_id == comm.id
            )
        )
        if not job or not job.source_url:
            raise HTTPException(status_code=404, detail="Syncable Google Sheet import not found.")
        job.last_attempted_sync_at = datetime.now(timezone.utc)
        db.commit()
        comm_id = comm.id
        job_source_url = job.source_url
        job_source_label = job.source_label
        job_mapping_json = job.mapping_json
        job_content_hash = job.content_hash

    try:
        csv_text, _ = await import_service.fetch_google_sheet_csv(job_source_url)
    except HTTPException as exc:
        with request_db_session(request) as db:
            job_row = db.scalar(select(SpreadsheetImport).where(SpreadsheetImport.id == import_id))
            if job_row:
                job_row.sync_status = "UNAVAILABLE"
                db.commit()
        raise exc

    headers, rows = import_service.parse_csv_bytes(csv_text.encode("utf-8"))
    mapping = json.loads(job_mapping_json)
    with request_db_session(request) as db:
        result = import_service.commit_spreadsheet_import(
            db,
            comm_id,
            source_type="GOOGLE_SHEET",
            source_label=job_source_label,
            source_url=job_source_url,
            headers=headers,
            rows=rows,
            mapping_override=mapping,
            overwrite_manual=overwrite_manual,
        )
    result["changed_from_previous"] = result["content_hash"] != job_content_hash
    return result


# ---------------------------------------------------------------------------
# Trust & Account Watch + Activity Feed
# ---------------------------------------------------------------------------

class WatchlistAddRequest(BaseModel):
    community_player_id: str
    reason: str = Field(..., min_length=2, max_length=500)
    source_url: str | None = Field(default=None, max_length=500)


class WatchlistReviewRequest(BaseModel):
    status: str = Field(..., pattern="^(WATCHING|REVIEWED|DISMISSED)$")
    review_note: str | None = Field(default=None, max_length=1000)
    reviewed_by: str = "Host"


class TrustReportRequest(BaseModel):
    community_player_id: str
    summary: str = Field(..., min_length=3, max_length=500)
    source_url: str | None = Field(default=None, max_length=500)
    category: str = Field(default="COMMUNITY_REPORT", pattern="^COMMUNITY_REPORT$")


@router.get("/trust/overview")
def trust_overview(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return trust_service.get_trust_overview(db, comm.id)


@router.post("/trust/players/{player_id}/check")
async def run_trust_check(
    player_id: str,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"trust_check:{member.id}"),
        max_calls=25,
        window_seconds=60,
        detail="Too many trust check requests. Wait briefly before retrying.",
    )
    with request_db_session(request) as db:
        comm_id = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )[0].id
    return await trust_service.run_trust_check_for_player(
        None,
        comm_id,
        player_id,
        session_factory=lambda: request_db_session(request),
    )


@router.post("/trust/watchlist")
def add_watchlist(
    payload: WatchlistAddRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return trust_service.add_watchlist_entry(
        db, comm.id, payload.community_player_id, payload.reason, payload.source_url
    )


@router.patch("/trust/watchlist/{entry_id}")
def review_watchlist(
    entry_id: str,
    payload: WatchlistReviewRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    comm, _role = community_service.resolve_community_context(
        db, member, request.headers.get("X-Community-Id"), require_admin=True
    )
    return trust_service.review_watchlist_entry(
        db, comm.id, entry_id, payload.status, payload.review_note, payload.reviewed_by
    )


@router.post("/trust/reports")
def add_trust_report(
    payload: TrustReportRequest,
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
    db: Session = Depends(get_db),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"trust_reports:{member.id}"),
        max_calls=15,
        window_seconds=300,
        detail="Too many trust reports submitted. Wait before submitting another.",
    )
    comm = community_service.resolve_active_community(db, member, request.headers.get("X-Community-Id"))
    return trust_service.add_community_trust_report(
        db, comm.id, payload.community_player_id, payload.summary, payload.source_url, "COMMUNITY_REPORT"
    )


@router.post("/trust/refresh-watched")
async def refresh_watched(
    request: Request,
    member: auth_service.Principal = Depends(auth_service.require_member),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"trust_refresh:{member.id}"),
        max_calls=10,
        window_seconds=60,
        detail="Too many watchlist refresh requests. Try again shortly.",
    )
    with request_db_session(request) as db:
        comm, _role = community_service.resolve_community_context(
            db, member, request.headers.get("X-Community-Id"), require_admin=True
        )
        comm_id = comm.id
        entries = db.scalars(
            select(WatchlistEntry).where(
                WatchlistEntry.community_id == comm.id, WatchlistEntry.status == "WATCHING"
            )
        ).all()
        target_cp_ids: list[str] = []
        for w in entries[:15]:
            cp = db.scalar(
                select(CommunityPlayer)
                .options(joinedload(CommunityPlayer.player))
                .where(
                    CommunityPlayer.community_id == comm.id,
                    CommunityPlayer.player_id == w.player_id,
                    CommunityPlayer.is_active.is_(True),
                )
            )
            if cp and cp.player.steam_id64:
                target_cp_ids.append(cp.id)

    checked = 0
    for cp_id in target_cp_ids:
        await trust_service.run_trust_check_for_player(
            None,
            comm_id,
            cp_id,
            session_factory=lambda: request_db_session(request),
        )
        checked += 1

    with request_db_session(request) as db:
        overview = trust_service.get_trust_overview(db, comm_id)
    return {"checked": checked, "overview": overview}


# ---------------------------------------------------------------------------
# Canonical Metrics, Operational Health & Optional Credentials Vault
# ---------------------------------------------------------------------------

class CredentialSaveRequest(BaseModel):
    api_key: str = Field(..., min_length=8, max_length=256)
    validate_live: bool = False


class CredentialValidateRequest(BaseModel):
    api_key: str | None = Field(default=None, max_length=256)


@router.get("/metrics/registry")
def metrics_registry(_member: auth_service.Principal = Depends(auth_service.require_member)):
    return {"metrics": metric_registry.get_canonical_metric_registry()}


@router.get("/ops/overview")
def operational_overview(
    request: Request,
    admin: auth_service.Principal = Depends(auth_service.require_platform_admin),
    db: Session = Depends(get_db),
):
    comm = community_service.resolve_active_community(db, admin, request.headers.get("X-Community-Id"))
    return ops_service.get_operational_overview(db, comm.id)


@router.get("/ops/metrics")
def operational_metrics(
    request: Request,
    admin: auth_service.Principal = Depends(auth_service.require_platform_admin),
    db: Session = Depends(get_db),
):
    comm = community_service.resolve_active_community(db, admin, request.headers.get("X-Community-Id"))
    overview = ops_service.get_operational_overview(db, comm.id)
    return {
        "database": overview["database"],
        "scheduler": overview["scheduler"],
        "providers": overview["providers"],
        "telemetry": telemetry_service.get_telemetry_snapshot(),
    }


@router.post("/demos/analyze")
async def analyze_demo(
    request: Request,
    file: UploadFile = File(...),
    admin: auth_service.Principal = Depends(auth_service.require_platform_admin),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"demo_upload:{admin.id}"),
        max_calls=8,
        window_seconds=300,
        detail="Too many demo uploads in 5 minutes. Wait briefly before retrying.",
    )
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > demo_service.MAX_DEMO_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Demo exceeds maximum upload size ({demo_service.MAX_DEMO_BYTES // (1024 * 1024)} MB).",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    return await demo_service.analyze_demo_upload(file.filename or "replay.dem", raw)


@router.get("/settings/credentials")
def list_credentials(_admin: auth_service.Principal = Depends(auth_service.require_platform_admin)):
    if sys.platform == "win32":
        backend_label = "windows_dpapi_vault"
    elif (os.getenv("STACKFORGE_VAULT_KEY") or "").strip():
        backend_label = "fernet_encrypted_vault"
    else:
        backend_label = "environment_only"
    return {
        "keyless_mode_supported": True,
        "storage_backend": backend_label,
        "runtime_mode": resolve_runtime_mode(),
        "credentials": secrets_service.list_credentials_status(),
    }


@router.put("/settings/credentials/{provider}")
async def save_credential(
    provider: str,
    payload: CredentialSaveRequest,
    request: Request,
    admin: auth_service.Principal = Depends(auth_service.require_admin),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"creds:{admin.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many credential updates. Try again in a minute.",
    )
    if provider not in ("steam", "faceit", "leetify"):
        raise HTTPException(status_code=404, detail="Unsupported credential provider.")
    try:
        status_out = secrets_service.save_secret(provider, payload.api_key)  # type: ignore[arg-type]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    validation = None
    if payload.validate_live:
        validation = await secrets_service.validate_provider_credential(provider, payload.api_key)  # type: ignore[arg-type]
    return {"credential": status_out, "validation": validation}


@router.post("/settings/credentials/{provider}/validate")
async def validate_credential(
    provider: str,
    request: Request,
    payload: CredentialValidateRequest | None = None,
    admin: auth_service.Principal = Depends(auth_service.require_admin),
):
    auth_service.check_rate_limit(
        auth_service._client_key(request, f"creds_validate:{admin.id}"),
        max_calls=20,
        window_seconds=60,
        detail="Too many credential validation attempts. Try again in a minute.",
    )
    if provider not in ("steam", "faceit", "leetify"):
        raise HTTPException(status_code=404, detail="Unsupported credential provider.")
    candidate = payload.api_key if payload else None
    return await secrets_service.validate_provider_credential(provider, candidate)  # type: ignore[arg-type]


@router.delete("/settings/credentials/{provider}")
def delete_credential(
    provider: str,
    _admin: auth_service.Principal = Depends(auth_service.require_admin),
):
    if provider not in ("steam", "faceit", "leetify"):
        raise HTTPException(status_code=404, detail="Unsupported credential provider.")
    return {"credential": secrets_service.delete_secret(provider)}  # type: ignore[arg-type]
