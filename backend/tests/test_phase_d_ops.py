from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import InvalidToken
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app.config import validate_runtime_configuration
from app.database import Base, build_engine, get_db
from app.main import app
from app.migrations import run_migrations
from app.services import auth_service, telemetry_service
from scripts import backup_db, restore_db


def _setup_client(tmp_path: Path):
    db_file = tmp_path / "phase_d.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return db_file, engine, TestSession, TestClient(app)


def test_d2_d3_startup_env_validation_telemetry_and_security_headers(tmp_path: Path):
    telemetry_service.telemetry_registry.reset_for_tests()
    auth_service.clear_rate_limits_for_tests()

    pg_test_url = "postgresql://localhost/stackforge_test"
    # HOSTED_FREE without STACKFORGE_VAULT_KEY returns non-fatal warning unless strict env enabled
    with patch.dict(
        "os.environ",
        {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_VAULT_KEY": "", "STACKFORGE_STRICT_ENV": "0"},
    ):
        warnings = validate_runtime_configuration(pg_test_url)
        assert any("STACKFORGE_VAULT_KEY" in w for w in warnings)

    with patch.dict(
        "os.environ",
        {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_VAULT_KEY": "", "STACKFORGE_STRICT_ENV": "1"},
    ):
        with pytest.raises(RuntimeError, match="STACKFORGE_VAULT_KEY"):
            validate_runtime_configuration(pg_test_url)

    _, engine, _, client = _setup_client(tmp_path)
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            # Trigger unauthenticated auth failure -> counted in telemetry + security headers present
            unauth = client.get("/api/ops/metrics")
            assert unauth.status_code == 401
            assert unauth.headers.get("X-Content-Type-Options") == "nosniff"
            assert unauth.headers.get("X-Frame-Options") == "DENY"
            assert unauth.headers.get("X-Request-Id")

            owner = client.post(
                "/api/auth/signup",
                json={"email": "ops_host@stackforge.gg", "username": "OpsHost", "password": "OwnerPassword123"},
            ).json()
            hdr = {"Authorization": f"Bearer {owner['token']}"}

            metrics_res = client.get("/api/ops/metrics", headers=hdr)
            assert metrics_res.status_code == 200
            body = metrics_res.json()
            assert body["database"]["status"] == "ok"
            assert body["telemetry"]["total_requests"] >= 2
            assert body["telemetry"]["auth_failures"] >= 1
            assert body["telemetry"]["latency_ms"]["p95"] >= 0.0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_d4_sqlite_backup_tamper_detection_and_encrypted_restore(tmp_path: Path):
    db_file, engine, _, client = _setup_client(tmp_path)
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            owner = client.post(
                "/api/auth/signup",
                json={"email": "bk_host@stackforge.gg", "username": "BackupHost", "password": "OwnerPassword123"},
            ).json()
            hdr = {"Authorization": f"Bearer {owner['token']}"}
            players = client.post("/api/players/seed-demo", headers=hdr).json()
            assert len(players) >= 10
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

    backup_dir = tmp_path / "backups"
    res = backup_db.backup_sqlite_database(db_file, backup_dir, encrypt=False)
    backup_path = Path(res["backup_path"])
    assert backup_path.is_file()
    assert res["encrypted"] is False

    # Isolated restore to a brand-new temp target DB
    restored_db = tmp_path / "restored.db"
    restore_res = restore_db.restore_sqlite_backup(backup_path, restored_db)
    assert restore_res["checksum_verified"] is True
    assert restore_res["integrity_check"] == "ok"
    assert restore_res["table_count"] >= 10

    # Safety gate refuses to overwrite existing DB unless force=True
    with pytest.raises(FileExistsError):
        restore_db.restore_sqlite_backup(backup_path, restored_db, force=False)

    # Checksum & size tampering detection reject corrupted backups (fail-closed)
    bad_size = tmp_path / "corrupt_size.db"
    bad_size.write_bytes(b"tampered-bytes")
    manifest = backup_path.with_name(f"{backup_path.name}.manifest.json")
    with pytest.raises(ValueError, match="Size mismatch"):
        restore_db.restore_sqlite_backup(bad_size, tmp_path / "out_size.db", manifest_file=manifest)

    same_len = bytearray(backup_path.read_bytes())
    same_len[0] ^= 0xFF
    corrupted = tmp_path / "corrupt.db"
    corrupted.write_bytes(bytes(same_len))
    with pytest.raises(ValueError, match="Checksum mismatch"):
        restore_db.restore_sqlite_backup(corrupted, tmp_path / "out.db", manifest_file=manifest)

    # Missing manifest must fail closed
    no_manifest_backup = tmp_path / "no_manifest.db"
    no_manifest_backup.write_bytes(backup_path.read_bytes())
    with pytest.raises(FileNotFoundError, match="Mandatory backup manifest missing"):
        restore_db.restore_sqlite_backup(no_manifest_backup, tmp_path / "out2.db")

    # Encrypted backup + restore using STACKFORGE_VAULT_KEY
    with patch.dict("os.environ", {"STACKFORGE_VAULT_KEY": "test-vault-passphrase-2026"}):
        enc_res = backup_db.backup_sqlite_database(db_file, backup_dir, encrypt=True)
        enc_path = Path(enc_res["backup_path"])
        assert enc_res["encrypted"] is True
        enc_restored = restore_db.restore_sqlite_backup(enc_path, tmp_path / "restored_enc.db")
        assert enc_restored["integrity_check"] == "ok"

    with patch.dict("os.environ", {"STACKFORGE_VAULT_KEY": "wrong-passphrase"}):
        with pytest.raises(InvalidToken):
            restore_db.restore_sqlite_backup(enc_path, tmp_path / "restored_fail.db")


def test_d5_rate_limits_on_invites_generate_and_elo_adjust(tmp_path: Path):
    auth_service.clear_rate_limits_for_tests()
    _, engine, _, client = _setup_client(tmp_path)
    try:
        with patch.dict("os.environ", {"STACKFORGE_RUNTIME_MODE": "HOSTED_FREE", "STACKFORGE_ALLOW_EPHEMERAL_SQLITE": "1"}):
            owner = client.post(
                "/api/auth/signup",
                json={"email": "rl_host@stackforge.gg", "username": "RLHost", "password": "OwnerPassword123"},
            ).json()
            hdr = {"Authorization": f"Bearer {owner['token']}"}
            players = client.post("/api/players/seed-demo", headers=hdr).json()
            rm = client.post("/api/rooms", json={"title": "RL Room"}, headers=hdr).json()
            client.put(
                f"/api/rooms/{rm['id']}/roster",
                json={"community_player_ids": [p["id"] for p in players[:10]]},
                headers=hdr,
            )

            # Invite redeem brute-force guard (max 15 calls / 300s)
            for idx in range(15):
                resp = client.post(f"/api/community/invites/BADCODE{idx}/accept", headers=hdr)
                assert resp.status_code == 404
            blocked_inv = client.post("/api/community/invites/BADCODE99/accept", headers=hdr)
            assert blocked_inv.status_code == 429

            # Matchmaking generation rate limit (max 40 calls / 60s)
            for idx in range(40):
                resp = client.post(f"/api/rooms/{rm['id']}/generate", json={"seed": idx + 1}, headers=hdr)
                assert resp.status_code == 200
            blocked_gen = client.post(f"/api/rooms/{rm['id']}/generate", json={"seed": 999}, headers=hdr)
            assert blocked_gen.status_code == 429

            # Elo adjust rate limit (max 30 calls / 60s)
            for idx in range(30):
                resp = client.post(
                    "/api/community/elo/adjust",
                    json={"community_player_id": players[0]["id"], "delta": 1.0, "reason": f"Test {idx}"},
                    headers=hdr,
                )
                assert resp.status_code == 200
            blocked_elo = client.post(
                "/api/community/elo/adjust",
                json={"community_player_id": players[0]["id"], "delta": 1.0, "reason": "Overflow"},
                headers=hdr,
            )
            assert blocked_elo.status_code == 429
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        auth_service.clear_rate_limits_for_tests()
