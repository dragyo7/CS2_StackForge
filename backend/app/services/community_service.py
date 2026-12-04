from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Community, CommunityInvite, CommunityMembership, CommunityPlayer, User
from app.services import auth_service, player_service


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug[:90] or f"community-{secrets.token_hex(3)}"


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def normalize_invite_role(raw_role: str | None) -> str:
    up = (raw_role or "MEMBER").strip().upper()
    if up == "HOST":
        return "OWNER"
    if up == "MODERATOR":
        return "ADMIN"
    if up not in ("OWNER", "ADMIN", "MEMBER"):
        raise HTTPException(status_code=422, detail=f"Unsupported role '{raw_role}'. Expected OWNER, ADMIN, or MEMBER.")
    return up


def resolve_active_community(
    db: Session,
    principal: auth_service.Principal | None = None,
    community_id: str | None = None,
) -> Community:
    """Resolves the requested community (if authorized) or falls back to the default community."""
    if community_id and community_id.strip():
        comm = db.scalar(select(Community).where(Community.id == community_id.strip()))
        if not comm:
            raise HTTPException(status_code=404, detail="Community not found.")
        if principal and not principal.is_local_dev_bypass and not principal.is_owner:
            if comm.slug != player_service.DEFAULT_COMMUNITY_SLUG:
                mem = db.scalar(
                    select(CommunityMembership).where(
                        CommunityMembership.community_id == comm.id,
                        CommunityMembership.user_id == principal.id,
                    )
                )
                if not mem:
                    raise HTTPException(status_code=403, detail="You are not a member of this private community.")
        return comm
    return player_service.get_or_create_default_community(db)


def list_communities_for_principal(db: Session, principal: auth_service.Principal) -> list[dict[str, Any]]:
    default_comm = player_service.get_or_create_default_community(db)
    all_comms = db.scalars(select(Community).order_by(Community.created_at.asc())).all()

    memberships: dict[str, CommunityMembership] = {}
    if not principal.is_local_dev_bypass:
        for m in db.scalars(select(CommunityMembership).where(CommunityMembership.user_id == principal.id)).all():
            memberships[m.community_id] = m

    counts = dict(
        db.execute(
            select(CommunityPlayer.community_id, func.count(CommunityPlayer.id))
            .where(CommunityPlayer.is_active.is_(True), CommunityPlayer.is_archived.is_(False))
            .group_by(CommunityPlayer.community_id)
        ).all()
    )

    out: list[dict[str, Any]] = []
    for c in all_comms:
        mem = memberships.get(c.id)
        if not principal.is_local_dev_bypass and not principal.is_owner:
            if c.id != default_comm.id and mem is None:
                continue
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "slug": c.slug,
                "visibility": c.visibility,
                "description": c.description,
                "active_players": int(counts.get(c.id, 0)),
                "effective_role": mem.role if mem else principal.role,
                "created_at": c.created_at,
            }
        )
    return out


def create_community(
    db: Session,
    principal: auth_service.Principal,
    name: str,
    *,
    description: str | None = None,
    visibility: str = "PRIVATE",
) -> dict[str, Any]:
    clean_name = name.strip()
    if len(clean_name) < 2:
        raise HTTPException(status_code=422, detail="Community name must be at least 2 characters.")
    vis = visibility.strip().upper()
    if vis not in ("PRIVATE", "INVITE_ONLY"):
        raise HTTPException(status_code=422, detail="Visibility must be PRIVATE or INVITE_ONLY.")

    base_slug = _slugify(clean_name)
    slug = base_slug
    if db.scalar(select(Community).where(Community.slug == slug)):
        slug = f"{base_slug[:80]}-{secrets.token_hex(3)}"

    comm = Community(
        name=clean_name,
        slug=slug,
        visibility=vis,
        description=description.strip()[:400] if description and description.strip() else None,
    )
    db.add(comm)
    db.flush()
    if not principal.is_local_dev_bypass:
        user_exists = db.scalar(select(User.id).where(User.id == principal.id))
        if user_exists:
            db.add(CommunityMembership(community_id=comm.id, user_id=principal.id, role="OWNER"))
    db.commit()
    db.refresh(comm)
    return {
        "id": comm.id,
        "name": comm.name,
        "slug": comm.slug,
        "visibility": comm.visibility,
        "description": comm.description,
        "active_players": 0,
        "effective_role": "OWNER",
        "created_at": comm.created_at,
    }


def update_community_settings(
    db: Session,
    community_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    visibility: str | None = None,
) -> Community:
    comm = db.scalar(select(Community).where(Community.id == community_id))
    if not comm:
        raise HTTPException(status_code=404, detail="Community not found.")
    if name is not None and name.strip():
        comm.name = name.strip()[:120]
    if description is not None:
        comm.description = description.strip()[:400] if description.strip() else None
    if visibility is not None:
        vis = visibility.strip().upper()
        if vis not in ("PRIVATE", "INVITE_ONLY"):
            raise HTTPException(status_code=422, detail="Visibility must be PRIVATE or INVITE_ONLY.")
        comm.visibility = vis
    db.commit()
    db.refresh(comm)
    return comm


def _invite_to_dict(inv: CommunityInvite) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    exp = _ensure_utc(inv.expires_at)
    is_expired = exp is not None and exp < now
    is_exhausted = inv.uses_count >= inv.max_uses
    status = "REVOKED" if inv.revoked else ("EXPIRED" if is_expired else ("USED_UP" if is_exhausted else "ACTIVE"))
    return {
        "id": inv.id,
        "community_id": inv.community_id,
        "invite_code": inv.invite_code,
        "label": inv.label,
        "target_role": inv.target_role,
        "created_by_name": inv.created_by_name,
        "max_uses": inv.max_uses,
        "uses_count": inv.uses_count,
        "expires_at": inv.expires_at,
        "revoked": inv.revoked,
        "status": status,
        "created_at": inv.created_at,
    }


def create_invite(
    db: Session,
    community_id: str,
    actor: auth_service.Principal,
    *,
    label: str | None = None,
    target_role: str = "MEMBER",
    max_uses: int = 10,
    expires_in_hours: int | None = 168,
) -> dict[str, Any]:
    role = normalize_invite_role(target_role)
    if role == "OWNER" and not actor.is_owner:
        raise HTTPException(status_code=403, detail="Only an OWNER / Host can issue OWNER invitations.")

    code = f"SF-{secrets.token_urlsafe(8).replace('-', '').replace('_', '')[:10].upper()}"
    expires_at = (
        datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)
        if expires_in_hours is not None and expires_in_hours > 0
        else None
    )
    inv = CommunityInvite(
        community_id=community_id,
        invite_code=code,
        label=label.strip()[:120] if label and label.strip() else None,
        target_role=role,
        created_by_user_id=None if actor.is_local_dev_bypass else actor.id,
        created_by_name=actor.username[:80],
        max_uses=max(1, min(100, int(max_uses))),
        uses_count=0,
        expires_at=expires_at,
        revoked=False,
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)
    return _invite_to_dict(inv)


def list_invites(db: Session, community_id: str) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(CommunityInvite)
        .where(CommunityInvite.community_id == community_id)
        .order_by(CommunityInvite.created_at.desc())
        .limit(50)
    ).all()
    return [_invite_to_dict(inv) for inv in rows]


def revoke_invite(db: Session, community_id: str, invite_id: str) -> dict[str, Any]:
    inv = db.scalar(
        select(CommunityInvite).where(
            CommunityInvite.id == invite_id,
            CommunityInvite.community_id == community_id,
        )
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Community invite not found.")
    inv.revoked = True
    db.commit()
    db.refresh(inv)
    return _invite_to_dict(inv)


def redeem_invite_for_user(db: Session, invite_code: str, user: User) -> dict[str, Any]:
    clean_code = invite_code.strip()
    inv = db.scalar(select(CommunityInvite).where(CommunityInvite.invite_code == clean_code))
    if not inv:
        raise HTTPException(status_code=404, detail="Invite code not found.")
    if inv.revoked:
        raise HTTPException(status_code=410, detail="This invite code has been revoked.")
    exp = _ensure_utc(inv.expires_at)
    if exp is not None and exp < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="This invite code has expired.")
    if inv.uses_count >= inv.max_uses:
        raise HTTPException(status_code=410, detail="This invite code has reached its maximum uses.")

    comm = db.scalar(select(Community).where(Community.id == inv.community_id))
    if not comm:
        raise HTTPException(status_code=404, detail="Target community no longer exists.")

    existing = db.scalar(
        select(CommunityMembership).where(
            CommunityMembership.community_id == comm.id,
            CommunityMembership.user_id == user.id,
        )
    )
    if existing:
        # Don't downgrade an existing higher role
        rank = {"MEMBER": 1, "ADMIN": 2, "OWNER": 3}
        if rank.get(inv.target_role, 1) > rank.get(existing.role, 1):
            existing.role = inv.target_role
    else:
        db.add(CommunityMembership(community_id=comm.id, user_id=user.id, role=inv.target_role))

    inv.uses_count += 1
    db.commit()
    return {
        "community_id": comm.id,
        "community_name": comm.name,
        "community_slug": comm.slug,
        "assigned_role": inv.target_role,
    }


def get_community_overview(db: Session, community: Community, principal: auth_service.Principal) -> dict[str, Any]:
    cps = db.scalars(
        select(CommunityPlayer).where(
            CommunityPlayer.community_id == community.id,
            CommunityPlayer.is_active.is_(True),
            CommunityPlayer.is_archived.is_(False),
        )
    ).all()
    avail_counts = {"AVAILABLE": 0, "MAYBE": 0, "UNAVAILABLE": 0, "IN_QUEUE": 0}
    for cp in cps:
        key = (cp.availability_status or "AVAILABLE").upper()
        if key not in avail_counts:
            key = "AVAILABLE"
        avail_counts[key] += 1

    return {
        "community": {
            "id": community.id,
            "name": community.name,
            "slug": community.slug,
            "visibility": community.visibility,
            "description": community.description,
            "active_players": len(cps),
            "availability_counts": avail_counts,
        },
        "viewer": {
            "id": principal.id,
            "username": principal.username,
            "role": principal.role,
            "is_admin": principal.is_admin,
            "is_owner": principal.is_owner,
            "linked_steam_id64": principal.linked_steam_id64,
        },
        "invites": list_invites(db, community.id) if principal.is_admin else [],
        "users": auth_service.list_users_for_admin(db) if principal.is_admin else [],
    }
