from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

from sqlalchemy import DateTime, MetaData, create_engine, delete, select


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _fernet_from_env():
    vault_key = (os.getenv("STACKFORGE_VAULT_KEY") or "").strip()
    if not vault_key:
        raise RuntimeError("STACKFORGE_VAULT_KEY must be set to restore encrypted backup.")
    from cryptography.fernet import Fernet

    derived = hashlib.pbkdf2_hmac("sha256", vault_key.encode("utf-8"), b"stackforge-fernet-vault-v1", 200_000)
    return Fernet(base64.urlsafe_b64encode(derived))


def _load_and_verify_manifest(backup_file: Path, manifest_file: Path | None, *, expected_engine: str) -> dict:
    if not backup_file.is_file():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")

    manifest_path = manifest_file or backup_file.with_name(f"{backup_file.name}.manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Mandatory backup manifest missing (fail-closed): {manifest_path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Corrupt backup manifest JSON: {manifest_path}") from exc

    if not isinstance(manifest, dict):
        raise ValueError("Invalid backup manifest structure.")
    for req_key in ("sha256", "engine", "encrypted", "bytes"):
        if req_key not in manifest:
            raise ValueError(f"Backup manifest missing required field '{req_key}'.")

    if manifest["engine"] != expected_engine:
        raise ValueError(
            f"Backup engine mismatch: manifest declares '{manifest['engine']}', expected '{expected_engine}'."
        )

    actual_bytes = backup_file.stat().st_size
    if int(manifest["bytes"]) != actual_bytes:
        raise ValueError(f"Size mismatch for {backup_file.name}: expected {manifest['bytes']} bytes, got {actual_bytes}")

    actual_sha = _sha256_file(backup_file)
    if actual_sha != manifest["sha256"]:
        raise ValueError(f"Checksum mismatch for {backup_file.name}: expected {manifest['sha256']}, got {actual_sha}")

    return manifest


def restore_sqlite_backup(
    backup_file: Path,
    target_db: Path,
    *,
    manifest_file: Path | None = None,
    force: bool = False,
) -> dict:
    manifest = _load_and_verify_manifest(backup_file, manifest_file, expected_engine="sqlite")

    if target_db.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing target DB without --force: {target_db}")

    target_db.parent.mkdir(parents=True, exist_ok=True)
    encrypted = bool(manifest["encrypted"])
    staged_plain = target_db.with_name(f".{target_db.name}.staging.tmp")
    rollback_copy = target_db.with_name(f".{target_db.name}.rollback.tmp")

    try:
        if encrypted:
            fernet = _fernet_from_env()
            plaintext = fernet.decrypt(backup_file.read_bytes())
            staged_plain.write_bytes(plaintext)
        else:
            shutil.copyfile(backup_file, staged_plain)

        # Verify SQLite structural integrity on staged file BEFORE touching target_db.
        staged_conn = sqlite3.connect(str(staged_plain))
        try:
            integrity = staged_conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError(f"Backup SQLite failed PRAGMA integrity_check: {integrity}")
            tables = [
                row[0]
                for row in staged_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                ).fetchall()
            ]
        finally:
            staged_conn.close()

        had_existing = target_db.exists()
        if had_existing:
            shutil.copyfile(target_db, rollback_copy)
        try:
            os.replace(staged_plain, target_db)
        except Exception:
            if had_existing and rollback_copy.exists():
                shutil.copyfile(rollback_copy, target_db)
            raise
        finally:
            if rollback_copy.exists():
                rollback_copy.unlink()
    finally:
        if staged_plain.exists():
            staged_plain.unlink()

    return {
        "restored_to": str(target_db),
        "engine": "sqlite",
        "checksum_verified": True,
        "sha256": manifest["sha256"],
        "integrity_check": "ok",
        "table_count": len(tables),
    }


def _coerce_column_value(col, val):
    if val is None:
        return None
    if isinstance(col.type, DateTime) and isinstance(val, str):
        parsed = datetime.fromisoformat(val)
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return val


def restore_postgres_logical_snapshot(
    backup_file: Path,
    database_url: str,
    *,
    manifest_file: Path | None = None,
    force: bool = False,
) -> dict:
    manifest = _load_and_verify_manifest(backup_file, manifest_file, expected_engine="postgresql")
    if not database_url.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
        raise ValueError("Target database URI must be PostgreSQL for PostgreSQL logical snapshot restore.")

    raw_bytes = backup_file.read_bytes()
    if bool(manifest["encrypted"]):
        fernet = _fernet_from_env()
        raw_bytes = fernet.decrypt(raw_bytes)

    try:
        payload = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Corrupt or unreadable gzip JSON snapshot: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid snapshot payload root; expected JSON object keyed by table name.")

    clean_url = database_url
    if clean_url.startswith("postgres://"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgres://") :]
    elif clean_url.startswith("postgresql://"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgresql://") :]

    engine = create_engine(clean_url, pool_pre_ping=True)
    try:
        metadata = MetaData()
        metadata.reflect(bind=engine)
        known_tables = set(metadata.tables.keys())
        unknown = [t for t in payload.keys() if t not in known_tables]
        if unknown:
            raise ValueError(f"Snapshot contains unknown or schema-mismatched tables: {', '.join(unknown)}")

        with engine.begin() as conn:
            if not force:
                for tbl in metadata.sorted_tables:
                    existing_row = conn.execute(select(tbl).limit(1)).first()
                    if existing_row is not None:
                        raise FileExistsError(
                            f"Refusing to overwrite non-empty target PostgreSQL table '{tbl.name}' without --force."
                        )
            else:
                for tbl in reversed(metadata.sorted_tables):
                    conn.execute(delete(tbl))

            restored_counts: dict[str, int] = {}
            for tbl in metadata.sorted_tables:
                raw_rows = payload.get(tbl.name, [])
                if not isinstance(raw_rows, list):
                    raise ValueError(f"Invalid row list for table '{tbl.name}'.")
                if raw_rows:
                    cols = {c.name: c for c in tbl.columns}
                    prepared = [
                        {k: _coerce_column_value(cols[k], v) for k, v in row.items() if k in cols}
                        for row in raw_rows
                    ]
                    conn.execute(tbl.insert(), prepared)
                restored_counts[tbl.name] = len(raw_rows)

            expected_counts = manifest.get("row_counts")
            if isinstance(expected_counts, dict):
                for tbl_name, exp_count in expected_counts.items():
                    if restored_counts.get(tbl_name, 0) != int(exp_count):
                        raise RuntimeError(
                            f"Row count mismatch after restore for '{tbl_name}': expected {exp_count}, got {restored_counts.get(tbl_name)}"
                        )
    finally:
        engine.dispose()

    return {
        "restored_to": "postgresql",
        "engine": "postgresql",
        "checksum_verified": True,
        "sha256": manifest["sha256"],
        "table_count": len(restored_counts),
        "row_counts": restored_counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify and restore a StackForge SQLite or PostgreSQL backup cleanly.")
    parser.add_argument("--backup", required=True, help="Path to backup file")
    parser.add_argument("--target", required=True, help="Target SQLite DB path or postgresql:// URI")
    parser.add_argument("--manifest", required=False, help="Optional explicit manifest JSON path")
    parser.add_argument("--force", action="store_true", help="Allow overwriting existing data")
    args = parser.parse_args(argv)

    bpath = Path(args.backup).resolve()
    mpath = Path(args.manifest).resolve() if args.manifest else None
    if args.target.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
        res = restore_postgres_logical_snapshot(bpath, args.target, manifest_file=mpath, force=args.force)
    else:
        raw_target = args.target[len("sqlite:///") :] if args.target.startswith("sqlite:///") else args.target
        res = restore_sqlite_backup(bpath, Path(raw_target).resolve(), manifest_file=mpath, force=args.force)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
