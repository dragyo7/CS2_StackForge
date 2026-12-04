# StackForge — Backup & Disaster Recovery Runbook

**Scripts:** [backup_db.py](file:///d:/CS2_StackForge/backend/scripts/backup_db.py), [restore_db.py](file:///d:/CS2_StackForge/backend/scripts/restore_db.py)

---

## 1. Backup Strategy

| Deployment Mode | Primary Data Store | Backup Method | Verification |
|---|---|---|---|
| **Local SQLite (`stackforge.db`)** | Single SQLite file | Python `sqlite3.Connection.backup()` online snapshot + optional Fernet encryption (`--encrypt`) | `PRAGMA integrity_check == ok` + SHA-256 `.manifest.json` |
| **Hosted PostgreSQL (Neon / Self-Hosted)** | Managed PostgreSQL 16+ | Provider PITR / automated snapshots + portable logical export (`backup_db.py --source $DATABASE_URL`) or `pg_dump --format=custom` | SHA-256 `.manifest.json` + staging restore test |

> **Critical Invariant:** Never copy a live `stackforge.db` with `cp` or `Copy-Item` while the FastAPI server is serving writes. Always use `backup_db.py` (which invokes SQLite's online backup API).

---

## 2. Creating Backups

### SQLite (Unencrypted or Fernet-Encrypted)
```powershell
cd D:\CS2_StackForge\backend
# Plain online snapshot + SHA-256 manifest
.\.venv\Scripts\python.exe -m scripts.backup_db --source .\stackforge.db --dest-dir D:\Backups\StackForge

# Encrypted snapshot using STACKFORGE_VAULT_KEY
$env:STACKFORGE_VAULT_KEY = "<your-high-entropy-vault-passphrase>"
.\.venv\Scripts\python.exe -m scripts.backup_db --source .\stackforge.db --dest-dir D:\Backups\StackForge --encrypt
```

### PostgreSQL (Portable Python Snapshot or Native `pg_dump`)
```bash
# Option A: Portable Python logical gzip JSON snapshot + SHA-256 manifest
python -m scripts.backup_db --source "$DATABASE_URL" --dest-dir /backups/stackforge

# Option B: Native PostgreSQL custom dump when postgresql-client is available
pg_dump --format=custom --no-owner --no-privileges --file=stackforge.dump "$DATABASE_URL"
```

---

## 3. Verifying & Restoring Backups

`restore_db.py` enforces two safety gates before touching any destination database:
1. **Checksum Gate:** Recomputes SHA-256 against `.manifest.json` and aborts immediately on mismatch.
2. **Overwrite Gate:** Refuses to overwrite an existing database path unless `--force` is explicitly supplied.
3. **Post-Restore Integrity Gate:** Runs `PRAGMA integrity_check` and verifies table presence.

### Dry-Run Restore to Isolated Temp Path (Recommended Pre-Production Check)
```powershell
cd D:\CS2_StackForge\backend
.\.venv\Scripts\python.exe -m scripts.restore_db `
  --backup D:\Backups\StackForge\stackforge-YYYYMMDDTHHMMSSZ.db.enc `
  --target $env:TEMP\stackforge-restore-verify.db
```

### Restoring Production Local Database
1. Stop StackForge cleanly (`.\Start-StackForge.ps1 -Stop`).
2. Take a safety snapshot of the damaged/current file before overwriting.
3. Run `restore_db.py --backup <verified-file> --target D:\CS2_StackForge\backend\stackforge.db --force`.
4. Start StackForge and verify `GET /api/health` and `GET /api/ops/overview`.

---

## 4. Secret Vault & Migration Rollback

- **Credentials Vault:** Hosted deployments store provider keys in environment variables or Fernet-encrypted `.stackforge_secrets.dpapi.json` (`STACKFORGE_VAULT_KEY`). Back up `STACKFORGE_VAULT_KEY` in an external secret manager; encrypted backups cannot be decrypted without it.
- **Database Schema Rollback:** All StackForge schema migrations ([migrations.py](file:///d:/CS2_StackForge/backend/app/migrations.py)) are additive. Rolling back application releases to a prior Git commit keeps existing rows intact without destructive `DROP COLUMN` operations.
