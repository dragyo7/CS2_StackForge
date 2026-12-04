from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

from sqlalchemy import MetaData, create_engine, select


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_sqlite_database(source_db: Path, dest_dir: Path, *, encrypt: bool = False) -> dict:
    if not source_db.is_file():
        raise FileNotFoundError(f"SQLite source file not found: {source_db}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = dest_dir / f"{source_db.stem}-{stamp}.db"

    src_conn = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(out_file))
    try:
        src_conn.backup(dst_conn)
        integrity = dst_conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"SQLite backup integrity check failed: {integrity}")
    finally:
        dst_conn.close()
        src_conn.close()

    final_file = out_file
    encrypted = False
    if encrypt:
        vault_key = (os.getenv("STACKFORGE_VAULT_KEY") or "").strip()
        if not vault_key:
            raise RuntimeError("STACKFORGE_VAULT_KEY must be set when --encrypt is used.")
        from cryptography.fernet import Fernet

        derived = hashlib.pbkdf2_hmac("sha256", vault_key.encode("utf-8"), b"stackforge-fernet-vault-v1", 200_000)
        token = Fernet(base64.urlsafe_b64encode(derived)).encrypt(out_file.read_bytes())
        enc_file = out_file.with_suffix(".db.enc")
        enc_file.write_bytes(token)
        out_file.unlink()
        final_file = enc_file
        encrypted = True

    digest = _sha256_file(final_file)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "engine": "sqlite",
        "source_name": source_db.name,
        "backup_file": final_file.name,
        "bytes": final_file.stat().st_size,
        "encrypted": encrypted,
        "sha256": digest,
    }
    manifest_file = final_file.with_name(f"{final_file.name}.manifest.json")
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {**manifest, "backup_path": str(final_file), "manifest_path": str(manifest_file)}


def backup_postgres_logical_snapshot(database_url: str, dest_dir: Path) -> dict:
    """Create a portable, deterministic gzip JSON logical snapshot using SQLAlchemy without shell tools."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = dest_dir / f"stackforge-pg-{stamp}.json.gz"
    clean_url = database_url
    if clean_url.startswith("postgres://"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgres://") :]
    elif clean_url.startswith("postgresql://"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgresql://") :]

    engine = create_engine(clean_url, pool_pre_ping=True)
    try:
        metadata = MetaData()
        metadata.reflect(bind=engine)
        payload: dict[str, list[dict]] = {}
        with engine.connect() as conn:
            for table in metadata.sorted_tables:
                rows = conn.execute(select(table)).mappings().all()
                payload[table.name] = [
                    {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in dict(r).items()}
                    for r in rows
                ]
    finally:
        engine.dispose()

    with gzip.open(out_file, "wt", encoding="utf-8") as gz:
        json.dump(payload, gz, indent=2, default=str)

    digest = _sha256_file(out_file)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "engine": "postgresql",
        "backup_file": out_file.name,
        "bytes": out_file.stat().st_size,
        "table_count": len(payload),
        "encrypted": False,
        "sha256": digest,
    }
    manifest_file = out_file.with_name(f"{out_file.name}.manifest.json")
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {**manifest, "backup_path": str(out_file), "manifest_path": str(manifest_file)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create verified StackForge database backup + SHA-256 manifest.")
    parser.add_argument("--source", required=True, help="SQLite file path or postgresql:// URI")
    parser.add_argument("--dest-dir", required=True, help="Destination backup directory")
    parser.add_argument("--encrypt", action="store_true", help="Encrypt SQLite backup with STACKFORGE_VAULT_KEY")
    args = parser.parse_args(argv)

    dest = Path(args.dest_dir).resolve()
    if args.source.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
        res = backup_postgres_logical_snapshot(args.source, dest)
    else:
        raw_path = args.source[len("sqlite:///") :] if args.source.startswith("sqlite:///") else args.source
        res = backup_sqlite_database(Path(raw_path).resolve(), dest, encrypt=args.encrypt)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
