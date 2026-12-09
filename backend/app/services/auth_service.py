from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import Depends, Header, HTTPException, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import is_auth_required
from app.models import CommunityMembership, User, UserSession

SESSION_TTL_DAYS = 14
SESSION_COOKIE_NAME = "stackforge_session"
CSRF_COOKIE_NAME = "stackforge_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

ADMIN_ROLES = frozenset({"OWNER", "ADMIN", "HOST"})
VALID_ROLES = ("OWNER", "ADMIN", "MEMBER")

_LOGIN_ATTEMPTS: dict[str, list[datetime]] = defaultdict(list)
_ENDPOINT_RATE_BUCKETS: dict[str, list[datetime]] = defaultdict(list)
_RATE_LIMIT_LOCK = threading.Lock()
_BOOTSTRAP_LOCK = threading.Lock()


def _acquire_bootstrap_xact_lock(db: Session) -> None:
    """Serializes first-owner bootstrap and last-owner demotion checks across Postgres connections."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(8842101)"))


@dataclass(frozen=True)
class Principal:
    id: str
    email: str
    username: str
    role: str
    linked_steam_id64: str | None = None
    is_local_dev_bypass: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role.upper() in ADMIN_ROLES

    @property
    def is_owner(self) -> bool:
        return self.role.upper() in ("OWNER", "HOST")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 260_000)
    return f"pbkdf2_sha256$260000${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters_s, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iters_s))
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    raw = (os.getenv("STACKFORGE_TRUSTED_PROXIES") or "").strip()
    if not raw and (
        (os.getenv("RENDER") or "").strip().lower() == "true"
        or bool((os.getenv("RENDER_EXTERNAL_URL") or "").strip())
    ):
        raw = "10.0.0.0/8,172.16.0.0/12,100.64.0.0/10,127.0.0.1/32,::1/128"
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            nets.append(ipaddress.ip_network(p, strict=False))
        except ValueError:
            continue
    return nets


def _is_trusted_proxy(host: str | None) -> bool:
    if not host:
        return False
    nets = _trusted_proxy_networks()
    if not nets:
        return False
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return any(addr in net for net in nets)


def extract_client_ip(request: Request | None) -> str:
    host = "local"
    if request and request.client and request.client.host:
        host = request.client.host.strip()
    if request and _is_trusted_proxy(host):
        xff = request.headers.get("x-forwarded-for", "")
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        # Walk right-to-left past known trusted proxy hops; never trust arbitrary leftmost XFF values.
        for hop in reversed(hops):
            try:
                ipaddress.ip_address(hop)
            except ValueError:
                continue
            if not _is_trusted_proxy(hop):
                return hop
        for hop in hops:
            try:
                ipaddress.ip_address(hop)
                return hop
            except ValueError:
                continue
    return host


def _client_key(request: Request | None, scope: str) -> str:
    return f"{scope}:{extract_client_ip(request)}"


def _prune_bucket_store(store: dict[str, list[datetime]], cutoff: datetime) -> None:
    stale_keys = [k for k, vals in store.items() if not any(t > cutoff for t in vals)]
    for k in stale_keys:
        store.pop(k, None)


def check_rate_limit(bucket_key: str, *, max_calls: int, window_seconds: int, detail: str) -> None:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=window_seconds)
    with _RATE_LIMIT_LOCK:
        if len(_ENDPOINT_RATE_BUCKETS) > 512:
            _prune_bucket_store(_ENDPOINT_RATE_BUCKETS, cutoff)
        recent = [t for t in _ENDPOINT_RATE_BUCKETS.get(bucket_key, []) if t > cutoff]
        if len(recent) >= max_calls:
            _ENDPOINT_RATE_BUCKETS[bucket_key] = recent
            raise HTTPException(status_code=429, detail=detail)
        recent.append(now)
        _ENDPOINT_RATE_BUCKETS[bucket_key] = recent


def clear_rate_limits_for_tests() -> None:
    with _RATE_LIMIT_LOCK:
        _LOGIN_ATTEMPTS.clear()
        _ENDPOINT_RATE_BUCKETS.clear()


def _check_login_rate_limit(login_key: str) -> None:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=5)
    with _RATE_LIMIT_LOCK:
        if len(_LOGIN_ATTEMPTS) > 512:
            _prune_bucket_store(_LOGIN_ATTEMPTS, cutoff)
        recent = [t for t in _LOGIN_ATTEMPTS.get(login_key, []) if t > cutoff]
        if len(recent) >= 10:
            _LOGIN_ATTEMPTS[login_key] = recent
            raise HTTPException(status_code=429, detail="Too many login attempts. Try again in 5 minutes.")
        recent.append(now)
        _LOGIN_ATTEMPTS[login_key] = recent


def has_any_user(db: Session) -> bool:
    return (db.scalar(select(func.count(User.id))) or 0) > 0


def signup_mode() -> str:
    """'invite_only' (default whenever auth is required) or 'open' (legacy behaviour).

    invite_only: the first account must present STACKFORGE_OWNER_BOOTSTRAP_TOKEN (so a stranger
    who finds a fresh deployment cannot claim OWNER), and every later account must present a
    valid community invite code. open: first user becomes OWNER and anyone may join the default
    community, which is only appropriate for LOCAL single-machine use.
    """
    if not is_auth_required():
        return "open"
    raw = (os.getenv("STACKFORGE_SIGNUP_MODE") or "invite_only").strip().lower()
    return "open" if raw == "open" else "invite_only"


def _enforce_signup_policy(is_first: bool, invite_code: str | None) -> str | None:
    """Validate signup under the current mode. Returns the invite code still to be redeemed."""
    if signup_mode() == "open":
        return invite_code
    if is_first:
        expected = (os.getenv("STACKFORGE_OWNER_BOOTSTRAP_TOKEN") or "").strip()
        if not expected:
            raise HTTPException(
                status_code=403,
                detail="Owner bootstrap is locked. Set STACKFORGE_OWNER_BOOTSTRAP_TOKEN on the server and sign up with it.",
            )
        provided = (invite_code or "").strip()
        if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=403, detail="Invalid owner bootstrap token.")
        return None  # the bootstrap token is not a community invite
    if not invite_code or not invite_code.strip():
        raise HTTPException(status_code=403, detail="Signups are invite-only. Ask a community owner or admin for an invite code.")
    return invite_code


def signup_user(
    db: Session,
    email: str,
    username: str,
    password: str,
    *,
    invite_code: str | None = None,
) -> tuple[User, str]:
    clean_email = email.strip().lower()
    if len(password) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters.")
    pw_hash = hash_password(password)

    with _BOOTSTRAP_LOCK:
        _acquire_bootstrap_xact_lock(db)
        if db.scalar(select(User).where(User.email == clean_email)):
            raise HTTPException(status_code=409, detail="An account with this email already exists.")

        from app.services import community_service, player_service

        default_comm = player_service.get_or_create_default_community(db)

        # Bootstrap rule: strictly the first user in an empty database receives OWNER;
        # serialized lock guarantees concurrent first signups cannot elevate two OWNERs.
        # Non-first users remain global MEMBER regardless of any community invite role.
        is_first = not has_any_user(db)
        assigned_role = "OWNER" if is_first else "MEMBER"
        invite_code = _enforce_signup_policy(is_first, invite_code)

        user = User(
            email=clean_email,
            username=username.strip(),
            password_hash=pw_hash,
            role=assigned_role,
        )
        db.add(user)
        db.flush()

        if is_first:
            db.add(CommunityMembership(community_id=default_comm.id, user_id=user.id, role="OWNER"))

        if invite_code and invite_code.strip():
            community_service.redeem_invite_for_user(db, invite_code, user, auto_commit=False)
        elif not is_first:
            db.add(CommunityMembership(community_id=default_comm.id, user_id=user.id, role="MEMBER"))

        token = _create_session(db, user.id)
        db.commit()
        db.refresh(user)
        return user, token


def login_user(db: Session, email: str, password: str, *, client_ip: str = "local") -> tuple[User, str]:
    clean_email = email.strip().lower()
    attempt_key = f"{client_ip}:{clean_email}"
    _check_login_rate_limit(attempt_key)
    user = db.scalar(select(User).where(User.email == clean_email, User.is_active.is_(True)))
    if not user or not verify_password(password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    with _RATE_LIMIT_LOCK:
        _LOGIN_ATTEMPTS.pop(attempt_key, None)
    token = _create_session(db, user.id)
    db.commit()
    return user, token


def _create_session(db: Session, user_id: str) -> str:
    raw = secrets.token_urlsafe(32)
    sess = UserSession(
        user_id=user_id,
        token_hash=_hash_token(raw),
        expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS),
    )
    db.add(sess)
    return raw


def is_secure_request(request: Request | None = None) -> bool:
    if request is None:
        return False
    if request.url.scheme == "https":
        return True
    client_host = request.client.host if request.client else None
    if _is_trusted_proxy(client_host):
        return request.headers.get("x-forwarded-proto", "").lower() == "https"
    return False


def issue_auth_cookies(response: Response, raw_token: str, request: Request | None = None) -> str:
    """Sets HttpOnly session cookie + non-HttpOnly double-submit CSRF token cookie cleanly."""
    csrf_token = secrets.token_urlsafe(24)
    is_secure = is_secure_request(request)
    max_age = SESSION_TTL_DAYS * 86400
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=is_secure,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=is_secure,
        max_age=max_age,
        path="/",
    )
    return csrf_token


def clear_auth_cookies(response: Response, request: Request | None = None) -> None:
    is_secure = is_secure_request(request)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/", samesite="lax", httponly=True, secure=is_secure)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", samesite="lax", httponly=False, secure=is_secure)


def logout_token(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    th = _hash_token(raw_token)
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == th))
    if sess:
        db.delete(sess)
        db.commit()


def _lookup_session_user(db: Session, raw_token: str) -> User | None:
    if not raw_token:
        return None
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(raw_token)))
    if not sess:
        return None
    exp = sess.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < datetime.now(timezone.utc):
        return None
    return db.scalar(select(User).where(User.id == sess.user_id, User.is_active.is_(True)))


def extract_session_token(
    request: Request | None = None,
    authorization: str | None = None,
) -> tuple[str | None, str]:
    """
    Returns (raw_token, auth_source) where auth_source is 'bearer' | 'cookie' | 'none'.
    Explicit Bearer token takes precedence and does not require CSRF header validation.
    """
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1].strip()
        if raw:
            return raw, "bearer"
        return None, "bearer"
    if request is not None:
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie_tok:
            return cookie_tok.strip(), "cookie"
    return None, "none"


def get_optional_user(
    db: Session,
    authorization: str | None = Header(default=None),
    request: Request | None = None,
) -> User | None:
    raw, _src = extract_session_token(request=request, authorization=authorization)
    if not raw:
        return None
    return _lookup_session_user(db, raw)


def _enforce_csrf_if_cookie(request: Request, auth_source: str) -> None:
    if auth_source != "cookie":
        return
    if request.method.upper() in ("GET", "HEAD", "OPTIONS"):
        return
    cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME) or ""
    header_csrf = request.headers.get(CSRF_HEADER_NAME) or ""
    if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid for cookie session.")


_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _is_loopback_client(request: Request) -> bool:
    """True when the TCP peer is this machine (Starlette's TestClient reports 'testclient')."""
    host = request.client.host if request.client else ""
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def get_current_principal(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    raw, src = extract_session_token(request=request, authorization=authorization)
    if raw is not None or src == "bearer":
        from app.database import request_db_session

        with request_db_session(request) as db:
            user = _lookup_session_user(db, raw or "")
            if not user:
                raise HTTPException(status_code=401, detail="Invalid or expired authentication session.")
            principal = Principal(
                id=user.id,
                email=user.email,
                username=user.username,
                role=user.role.upper(),
                linked_steam_id64=user.linked_steam_id64,
                is_local_dev_bypass=False,
            )
        _enforce_csrf_if_cookie(request, src)
        return principal

    if is_auth_required():
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in before accessing StackForge.",
        )
    if not _is_loopback_client(request):
        # LOCAL mode's no-login convenience must never reach other machines (e.g. a container or
        # server bound to 0.0.0.0). Remote visitors need real accounts.
        raise HTTPException(
            status_code=401,
            detail=(
                "LOCAL mode only allows sign-in-free access from this computer. "
                "Set STACKFORGE_REQUIRE_AUTH=1 (or STACKFORGE_RUNTIME_MODE=HOSTED_FREE) to serve other devices."
            ),
        )

    return Principal(
        id="local-dev-host",
        email="local@stackforge.local",
        username="Local Host",
        role="OWNER",
        linked_steam_id64=None,
        is_local_dev_bypass=True,
    )


def require_member(principal: Principal = Depends(get_current_principal)) -> Principal:
    return principal


def require_platform_admin(principal: Principal = Depends(get_current_principal)) -> Principal:
    """Platform-wide administrative guard for server settings, telemetry, and community provisioning."""
    if not principal.is_local_dev_bypass and not principal.is_admin:
        raise HTTPException(status_code=403, detail="Platform owner or admin privileges required for this action.")
    return principal


def require_admin(principal: Principal = Depends(get_current_principal)) -> Principal:
    return require_platform_admin(principal)


def update_community_member_role(
    db: Session,
    community_id: str,
    target_user_id: str,
    new_role: str,
    actor: Principal,
    actor_effective_role: str,
) -> dict:
    clean_role = new_role.strip().upper()
    if clean_role == "HOST":
        clean_role = "OWNER"
    elif clean_role == "MODERATOR":
        clean_role = "ADMIN"
    if clean_role not in VALID_ROLES:
        raise HTTPException(status_code=422, detail=f"Invalid role '{new_role}'. Expected OWNER, ADMIN, or MEMBER.")
    if actor_effective_role not in ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Community owner or admin privileges required.")
    if clean_role == "OWNER" and actor_effective_role not in ("OWNER", "HOST"):
        raise HTTPException(status_code=403, detail="Only a community OWNER can promote another OWNER.")

    with _BOOTSTRAP_LOCK:
        _acquire_bootstrap_xact_lock(db)
        target_mem = db.scalar(
            select(CommunityMembership).where(
                CommunityMembership.community_id == community_id,
                CommunityMembership.user_id == target_user_id,
            )
        )
        target_user = db.scalar(select(User).where(User.id == target_user_id, User.is_active.is_(True)))
        if not target_user or not target_mem:
            raise HTTPException(status_code=404, detail="User is not a member of this community.")

        if target_mem.role.upper() in ("OWNER", "HOST") and actor_effective_role not in ("OWNER", "HOST"):
            raise HTTPException(status_code=403, detail="Only a community OWNER can change another OWNER's role.")

        if target_mem.role.upper() in ("OWNER", "HOST") and clean_role != "OWNER":
            owner_count = db.scalar(
                select(func.count(CommunityMembership.id)).where(
                    CommunityMembership.community_id == community_id,
                    CommunityMembership.role.in_(["OWNER", "HOST"]),
                )
            ) or 0
            if owner_count <= 1:
                raise HTTPException(status_code=409, detail="Cannot demote the last active community OWNER.")

        target_mem.role = clean_role
        db.commit()
        return {
            "id": target_user.id,
            "email": target_user.email,
            "username": target_user.username,
            "role": clean_role,
            "linked_steam_id64": target_user.linked_steam_id64,
        }


def link_own_steam(db: Session, actor: Principal, steam_input: str | None) -> str | None:
    if actor.is_local_dev_bypass:
        raise HTTPException(status_code=400, detail="Local host bypass mode does not use a persisted user account.")
    user = db.scalar(select(User).where(User.id == actor.id, User.is_active.is_(True)))
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")
    cleaned = steam_input.strip() if steam_input and steam_input.strip() else None
    if not cleaned:
        user.linked_steam_id64 = None
        db.commit()
        return None
    raise HTTPException(
        status_code=403,
        detail=(
            "Self-service Steam linking requires verified Steam OpenID authentication "
            "(POST /api/auth/me/steam/openid-verify). Unverified client SteamID64 claims are rejected; "
            "ask a community host/admin to bind your Steam account."
        ),
    )


_STEAM_OPENID_CLAIMED_RE = re.compile(r"^https?://steamcommunity\.com/openid/id/(7656119\d{10})/?$")


async def verify_and_link_steam_openid(
    db: Session,
    actor: Principal,
    openid_params: dict[str, str],
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    if actor.is_local_dev_bypass:
        raise HTTPException(status_code=400, detail="Local host bypass mode does not use a persisted user account.")
    user = db.scalar(select(User).where(User.id == actor.id, User.is_active.is_(True)))
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

    if openid_params.get("openid.ns") != "http://specs.openid.net/auth/2.0":
        raise HTTPException(status_code=422, detail="Invalid OpenID 2.0 namespace.")
    if openid_params.get("openid.mode") != "id_res":
        raise HTTPException(status_code=422, detail="Expected OpenID id_res assertion.")
    if openid_params.get("openid.op_endpoint") != "https://steamcommunity.com/openid/login":
        raise HTTPException(status_code=422, detail="Untrusted OpenID endpoint; expected Steam OpenID.")

    public_origin = (os.getenv("STACKFORGE_PUBLIC_ORIGIN") or "").strip().rstrip("/")
    return_to = openid_params.get("openid.return_to") or ""
    if public_origin and not return_to.startswith(public_origin):
        raise HTTPException(status_code=422, detail="OpenID return_to URL does not match STACKFORGE_PUBLIC_ORIGIN.")

    claimed_match = _STEAM_OPENID_CLAIMED_RE.match((openid_params.get("openid.claimed_id") or "").strip())
    if not claimed_match:
        raise HTTPException(status_code=422, detail="Invalid Steam OpenID claimed_id.")
    sid = claimed_match.group(1)

    verify_payload = {k: str(v) for k, v in openid_params.items() if k.startswith("openid.")}
    verify_payload["openid.mode"] = "check_authentication"

    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=False, transport=http_transport) as client:
            resp = await client.post("https://steamcommunity.com/openid/login", data=verify_payload)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach Steam OpenID to verify assertion.") from exc

    if resp.status_code != 200 or "is_valid:true" not in resp.text:
        raise HTTPException(status_code=403, detail="Steam OpenID verification failed (assertion rejected).")

    conflict = db.scalar(
        select(User).where(User.linked_steam_id64 == sid, User.id != user.id, User.is_active.is_(True))
    )
    if conflict:
        raise HTTPException(status_code=409, detail="This SteamID64 is already linked to another active user.")

    user.linked_steam_id64 = sid
    db.commit()
    return sid


def admin_link_user_steam(
    db: Session,
    community_id: str,
    target_user_id: str,
    steam_input: str | None,
) -> dict:
    mem = db.scalar(
        select(CommunityMembership).where(
            CommunityMembership.community_id == community_id,
            CommunityMembership.user_id == target_user_id,
        )
    )
    target = db.scalar(select(User).where(User.id == target_user_id, User.is_active.is_(True)))
    if not target or not mem:
        raise HTTPException(status_code=404, detail="User is not a member of this community.")

    cleaned = steam_input.strip() if steam_input and steam_input.strip() else None
    if not cleaned:
        target.linked_steam_id64 = None
        db.commit()
        return {"user_id": target.id, "linked_steam_id64": None}

    from app.services.steam_parser import is_valid_steam_id64, normalize_steam_url_or_id

    sid = cleaned if is_valid_steam_id64(cleaned) else normalize_steam_url_or_id(cleaned)[0]
    if not sid:
        raise HTTPException(
            status_code=422,
            detail="Provide a valid 17-digit SteamID64 or https://steamcommunity.com/profiles/<SteamID64> URL.",
        )
    conflict = db.scalar(
        select(User).where(User.linked_steam_id64 == sid, User.id != target.id, User.is_active.is_(True))
    )
    if conflict:
        raise HTTPException(status_code=409, detail="This SteamID64 is already linked to another active user.")

    target.linked_steam_id64 = sid
    db.commit()
    return {"user_id": target.id, "linked_steam_id64": sid}


def list_users_for_community(db: Session, community_id: str) -> list[dict]:
    rows = db.execute(
        select(User, CommunityMembership)
        .join(CommunityMembership, CommunityMembership.user_id == User.id)
        .where(
            CommunityMembership.community_id == community_id,
            User.is_active.is_(True),
        )
        .order_by(User.created_at.asc())
    ).all()
    return [
        {
            "id": u.id,
            "email": u.email,
            "username": u.username,
            "role": mem.role.upper(),
            "linked_steam_id64": u.linked_steam_id64,
            "created_at": u.created_at,
        }
        for u, mem in rows
    ]
