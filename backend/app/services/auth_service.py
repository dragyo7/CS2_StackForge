from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, HTTPException, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import is_auth_required
from app.models import User, UserSession

SESSION_TTL_DAYS = 14
SESSION_COOKIE_NAME = "stackforge_session"
CSRF_COOKIE_NAME = "stackforge_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

ADMIN_ROLES = frozenset({"OWNER", "ADMIN", "HOST"})
VALID_ROLES = ("OWNER", "ADMIN", "MEMBER")

_LOGIN_ATTEMPTS: dict[str, list[datetime]] = defaultdict(list)
_ENDPOINT_RATE_BUCKETS: dict[str, list[datetime]] = defaultdict(list)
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
            if not _is_trusted_proxy(hop):
                return hop
        if hops:
            return hops[0]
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
    if len(_ENDPOINT_RATE_BUCKETS) > 512:
        _prune_bucket_store(_ENDPOINT_RATE_BUCKETS, cutoff)
    recent = [t for t in _ENDPOINT_RATE_BUCKETS.get(bucket_key, []) if t > cutoff]
    if len(recent) >= max_calls:
        _ENDPOINT_RATE_BUCKETS[bucket_key] = recent
        raise HTTPException(status_code=429, detail=detail)
    recent.append(now)
    _ENDPOINT_RATE_BUCKETS[bucket_key] = recent


def clear_rate_limits_for_tests() -> None:
    _LOGIN_ATTEMPTS.clear()
    _ENDPOINT_RATE_BUCKETS.clear()


def _check_login_rate_limit(login_key: str) -> None:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=5)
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

        # Bootstrap rule: strictly the first user in an empty database receives OWNER;
        # serialized lock guarantees concurrent first signups cannot elevate two OWNERs.
        is_first = not has_any_user(db)
        assigned_role = "OWNER" if is_first else "MEMBER"

        user = User(
            email=clean_email,
            username=username.strip(),
            password_hash=pw_hash,
            role=assigned_role,
        )
        db.add(user)
        db.flush()

        if invite_code and invite_code.strip():
            from app.services import community_service

            redeemed = community_service.redeem_invite_for_user(db, invite_code, user)
            if not is_first and redeemed.get("assigned_role") in VALID_ROLES:
                user.role = redeemed["assigned_role"]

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


def require_admin(principal: Principal = Depends(get_current_principal)) -> Principal:
    if not principal.is_admin:
        raise HTTPException(status_code=403, detail="Owner or admin privileges required for this action.")
    return principal


def update_user_role(db: Session, target_user_id: str, new_role: str, actor: Principal) -> User:
    clean_role = new_role.strip().upper()
    if clean_role == "HOST":
        clean_role = "OWNER"
    elif clean_role == "MODERATOR":
        clean_role = "ADMIN"
    if clean_role not in VALID_ROLES:
        raise HTTPException(status_code=422, detail=f"Invalid role '{new_role}'. Expected OWNER, ADMIN, or MEMBER.")
    if not actor.is_admin:
        raise HTTPException(status_code=403, detail="Owner or admin privileges required.")
    if clean_role == "OWNER" and not actor.is_owner:
        raise HTTPException(status_code=403, detail="Only an OWNER can promote another OWNER.")

    with _BOOTSTRAP_LOCK:
        _acquire_bootstrap_xact_lock(db)
        target = db.scalar(select(User).where(User.id == target_user_id, User.is_active.is_(True)))
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")

        if target.role.upper() in ("OWNER", "HOST") and clean_role != "OWNER":
            owner_count = db.scalar(
                select(func.count(User.id)).where(User.is_active.is_(True), User.role.in_(["OWNER", "HOST"]))
            ) or 0
            if owner_count <= 1:
                raise HTTPException(status_code=409, detail="Cannot demote the last active OWNER.")

        target.role = clean_role
        db.commit()
        db.refresh(target)
        return target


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
    from app.services.steam_parser import is_valid_steam_id64, normalize_steam_url_or_id

    if is_valid_steam_id64(cleaned):
        sid = cleaned
    else:
        sid, _, _ = normalize_steam_url_or_id(cleaned)
    if not sid:
        raise HTTPException(
            status_code=422,
            detail="Provide a valid 17-digit SteamID64 or https://steamcommunity.com/profiles/<SteamID64> URL.",
        )
    user.linked_steam_id64 = sid
    db.commit()
    return sid


def list_users_for_admin(db: Session) -> list[dict]:
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.created_at.asc())).all()
    return [
        {
            "id": u.id,
            "email": u.email,
            "username": u.username,
            "role": u.role.upper(),
            "linked_steam_id64": u.linked_steam_id64,
            "created_at": u.created_at,
        }
        for u in users
    ]
