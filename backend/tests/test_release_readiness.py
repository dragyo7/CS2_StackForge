from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.services import demo_service


def test_local_mode_bypass_only_for_loopback_clients(monkeypatch):
    monkeypatch.setenv("STACKFORGE_RUNTIME_MODE", "LOCAL")
    monkeypatch.delenv("STACKFORGE_REQUIRE_AUTH", raising=False)
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        assert local.get("/api/players").status_code == 200
    with TestClient(app, client=("203.0.113.7", 50000)) as remote:
        r = remote.get("/api/players")
        assert r.status_code == 401
        assert "STACKFORGE_REQUIRE_AUTH" in r.json()["detail"]
    with TestClient(app, client=("172.17.0.1", 50000)) as docker_bridge:
        assert docker_bridge.get("/api/players").status_code == 401


def test_dockerfile_requires_auth_by_default():
    dockerfile = open(os.path.join(os.path.dirname(__file__), "..", "..", "Dockerfile"), encoding="utf-8").read()
    assert "STACKFORGE_REQUIRE_AUTH=1" in dockerfile


def test_license_present():
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    assert os.path.isfile(os.path.join(root, "LICENSE"))


@pytest.mark.anyio
async def test_analyze_uses_awpy_when_demoparser2_missing():
    assert demo_service._installed_demo_parser() in ("awpy", "demoparser2")
    with patch("app.services.demo_service._installed_demo_parser", return_value="awpy"):
        with pytest.raises(HTTPException) as exc:
            await demo_service.analyze_demo_upload("broken.dem", b"PBDEMS2\x00" + b"\x00" * 64, timeout_seconds=60)
    assert exc.value.status_code == 422
