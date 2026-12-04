from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def restore_sqlite_backup(
    backup_file: Path,
    target_db: Path,
    *,
    manifest_file: Path | None = None,
    force: bool = False,
) -> dict:
    if not backup_file.is_file():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")
    if target_db.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing target DB without --force: {target_db}")

    manifest_path = manifest_file or backup_file.with_name(f"{backup_file.name}.manifest.json")
    expected_sha: str | None = None
    encrypted = backup_file.suffix == ".enc"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected_sha = manifest.get("sha256")
        encrypted = bool(manifest.get("encrypted", encrypted))

    actual_sha = _sha256_file(backup_file)
    if expected_sha and actual_sha != expected_sha:
        raise ValueError(f"Checksum mismatch for {backup_file.name}: expected {expected_sha}, got {actual_sha}")

    target_db.parent.mkdir(parents=True, exist_ok=True)
    temp_plain: Path | None = None
    source_sqlite = backup_file
    if encrypted:
        vault_key = (os.getenv("STACKFORGE_VAULT_KEY") or "").strip()
        if not vault_key:
            raise RuntimeError("STACKFORGE_VAULT_KEY must be set to restore encrypted backup.")
        from cryptography.fernet import Fernet

        derived = hashlib.pbkdf2_hmac("sha256", vault_key.encode("utf-8"), b"stackforge-fernet-vault-v1", 200_000)
        plaintext = Fernet(base64.urlsafe_b64encode(derived)).decrypt(backup_file.read_bytes())
        temp_plain = target_db.with_suffix(".restore_tmp.db")
        temp_plain.write_bytes(plaintext)
        source_sqlite = temp_plain

    try:
        src_conn = sqlite3.connect(f"file:{source_sqlite}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(str(target_db))
        try:
            src_conn.backup(dst_conn)
            integrity = dst_conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError(f"Restored SQLite failed PRAGMA integrity_check: {integrity}")
            tables = [
                row[0]
                for row in dst_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                ).fetchall()
            ]
        finally:
            dst_conn.close()
            src_conn.close()
    finally:
        if temp_plain and temp_plain.exists():
            temp_plain.unlink()

    return {
        "restored_to": str(target_db),
        "checksum_verified": bool(expected_sha),
        "sha256": actual_sha,
        "integrity_check": "ok",
        "table_count": len(tables),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify and restore a StackForge SQLite backup cleanly.")
    parser.add_argument("--backup", required=True, help="Path to .db or .db.enc backup file")
    parser.add_argument("--target", required=True, help="Target SQLite DB path")
    parser.add_argument("--manifest", required=False, help="Optional explicit manifest JSON path")
    parser.add_argument("--force", action="store_true", help="Allow overwriting an existing target DB file")
    args = parser.parse_args(argv)

    res = restore_sqlite_backup(
        Path(args.backup).resolve(),
        Path(args.target).resolve(),
        manifest_file=Path(args.manifest).resolve() if args.manifest else None,
        force=args.force,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
