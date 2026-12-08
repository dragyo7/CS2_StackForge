from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.optimizer import engine as optimizer_engine
from app.services import auth_service


@pytest.fixture()
def invite_only_client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STACKFORGE_SIGNUP_MODE", "invite_only")
    db_engine = build_engine(f"sqlite:///{(tmp_path / 'signup.db').as_posix()}")
    Base.metadata.create_all(bind=db_engine)
    run_migrations(db_engine)
    Session = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override
    env = {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}
    with patch.dict(os.environ, env, clear=False):
        os.environ.pop("STACKFORGE_OWNER_BOOTSTRAP_TOKEN", None)
        with TestClient(app) as client:
            yield client
    app.dependency_overrides.clear()
    db_engine.dispose()


def _signup(client, email, code=None):
    body = {"email": email, "username": email.split("@")[0], "password": "Password1234"}
    if code is not None:
        body["invite_code"] = code
    return client.post("/api/auth/signup", json=body)


def test_signup_mode_defaults():
    with patch.dict(os.environ, {"STACKFORGE_RUNTIME_MODE": "LOCAL"}, clear=False):
        os.environ.pop("STACKFORGE_REQUIRE_AUTH", None)
        assert auth_service.signup_mode() == "open"
    with patch.dict(os.environ, {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE"}, clear=False):
        os.environ.pop("STACKFORGE_SIGNUP_MODE", None)
        assert auth_service.signup_mode() == "invite_only"


def test_first_owner_requires_bootstrap_token(invite_only_client):
    client = invite_only_client
    locked = _signup(client, "stranger@x.gg")
    assert locked.status_code == 403 and "bootstrap" in locked.json()["detail"].lower()
    with patch.dict(os.environ, {"STACKFORGE_OWNER_BOOTSTRAP_TOKEN": "boot-123"}):
        assert _signup(client, "stranger@x.gg", "wrong").status_code == 403
        ok = _signup(client, "owner@x.gg", "boot-123")
        assert ok.status_code == 200 and ok.json()["user"]["role"] == "OWNER"


def test_later_signups_need_valid_invite(invite_only_client):
    client = invite_only_client
    with patch.dict(os.environ, {"STACKFORGE_OWNER_BOOTSTRAP_TOKEN": "boot-123"}):
        owner_tok = _signup(client, "owner@x.gg", "boot-123").json()["token"]
    hdr = {"Authorization": f"Bearer {owner_tok}"}
    assert _signup(client, "random@x.gg").status_code == 403
    assert _signup(client, "random@x.gg", "SF-DOESNOTEXIST").status_code == 404
    inv = client.post("/api/community/invites", json={"target_role": "MEMBER", "max_uses": 1}, headers=hdr)
    assert inv.status_code in (200, 201), inv.text
    code = inv.json()["invite_code"]
    joined = _signup(client, "friend@x.gg", code)
    assert joined.status_code == 200 and joined.json()["user"]["role"] == "MEMBER"


def test_map_pool_defaults_to_current_active_duty_and_is_overridable():
    assert "cache" in optimizer_engine.DEFAULT_ACTIVE_DUTY_POOL
    assert "overpass" not in optimizer_engine.DEFAULT_ACTIVE_DUTY_POOL
    assert len(optimizer_engine.DEFAULT_ACTIVE_DUTY_POOL) == 7
    with patch.dict(os.environ, {"STACKFORGE_MAP_POOL": "de_mirage, Inferno ,nuke"}):
        assert optimizer_engine._load_map_pool() == ("mirage", "inferno", "nuke")
