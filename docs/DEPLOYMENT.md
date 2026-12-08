# StackForge — Deployment Guide (Production & Free Hosted Tier)

**Repository:** `D:\CS2_StackForge`  
**Recommended Hosted Stack:** Render Web Service (`Docker`, `HOSTED_FREE`) + External Persistent PostgreSQL (Neon Free or Managed Postgres 16+)

---

## 1. Production Architecture Overview

```mermaid
flowchart LR
    U["Players / Host Browser"] -->|HTTPS| P["Reverse Proxy / Render Edge"]
    P -->|":8001 (SPA + REST)"| A["StackForge Monolith (FastAPI + React Static Bundle, uid=999)"]
    A -->|"SQLAlchemy + psycopg3"| DB[("PostgreSQL 16 (Primary) / SQLite (Local)")]
    A -->|"HTTPS (Bounded Timeout & 429 Backoff)"| EXT["Steam XML/Web · Leetify v3 · FACEIT v4 · CSWatch"]
    A -->|"Env / Fernet Vault"| SEC["STACKFORGE_VAULT_KEY & API Keys"]
    OPS["Admin CLI (backup_db.py / restore_db.py)"] -->|"Online Snapshot + SHA-256"| BK[("Encrypted / Checksummed Backups")]
```

### Runtime Modes
- **`LOCAL` (Windows Desktop / Private LAN):** Uses local `backend/stackforge.db`, Windows DPAPI secret vault, and in-process `asyncio` refresh sweeps.
- **`HOSTED_FREE` / Containerized Production:** Blocks ephemeral SQLite on startup unless `STACKFORGE_ALLOW_EPHEMERAL_SQLITE=1` is explicitly supplied; mandates `DATABASE_URL=postgresql://...`; enforces authentication & RBAC on all workspace/player/match endpoints; disables continuous background sweeps in favor of request-driven TTL refreshes.

---

## 2. Container Build & Security Guarantees

- **Multi-stage [Dockerfile](../Dockerfile):**
  - Stage 1 (`node:24-slim`): deterministic `npm ci && npm run build` compiling React + TypeScript into `frontend/dist`.
  - Stage 2 (`python:3.12.10-slim`): installs pinned runtime dependencies from [backend/requirements.txt](../backend/requirements.txt), creates non-root user/group `stackforge` (`uid=999`), mounts SPA static assets cleanly under `/app/frontend/dist`, and exposes HTTP health check `GET /api/health`.
- **[.dockerignore](../.dockerignore):** Excludes local `backend/stackforge.db`, `backend/.env`, `*.dpapi.json`, `.venv`, `node_modules`, and `logs/` from container images.

---

## 3. Environment Variables

| Variable | Required in Hosted | Purpose |
|---|---|---|
| `STACKFORGE_RUNTIME_MODE` | Yes (`HOSTED_FREE`) | Enforces external Postgres, mandatory login auth, and request-driven refreshes |
| `DATABASE_URL` | Yes (`postgresql://...`) | Normalized automatically to `postgresql+psycopg://` (`pool_pre_ping=True`) |
| `STACKFORGE_VAULT_KEY` | Recommended (`STACKFORGE_STRICT_ENV=1` enforces) | Passphrase deriving Fernet AEAD encryption key for UI-saved secrets & encrypted backups |
| `CORS_ORIGINS` | Recommended | Comma-separated allowed origins (`RENDER_EXTERNAL_URL` is appended automatically on Render) |
| `STACKFORGE_TRUSTED_PROXIES` | Proxy-aware hosts | Explicit CIDR list for trusted reverse-proxy `X-Forwarded-For` parsing (Render private CIDRs auto-configured when `RENDER=true`) |
| `STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY` | Optional | Platform works keyless via Steam `?xml=1`, Leetify Public v3, and CSWatch; keys add Steam `GetPlayerBans` & higher quotas |
| `PROVIDER_TIMEOUT_SECONDS` | Optional (`4.0`) | External HTTP call timeout per attempt |
| `PROVIDER_CACHE_TTL_SECONDS` | Optional (`900`) | Freshness cache window for Steam profile refreshes |

---

## 4. Deploy Steps (Docker / Render + Neon)

1. **Provision PostgreSQL 16+:** Create a persistent database (e.g., Neon `postgresql://...?sslmode=require`). Avoid ephemeral container SQLite in hosted deployments.
2. **Optional Initial Migration (from existing SQLite):**
   ```powershell
   cd D:\CS2_StackForge\backend
   .\.venv\Scripts\python.exe -m app.migrate_db --source sqlite:///./stackforge.db --target "$env:DATABASE_URL"
   ```
3. **Configure Service Environment:** Set `STACKFORGE_RUNTIME_MODE=HOSTED_FREE`, `DATABASE_URL`, `STACKFORGE_VAULT_KEY`, and any optional provider keys in the host secret manager (`render.yaml` Blueprint preconfigures `HOSTED_FREE` defaults).
4. **Verify Health:** Poll `GET /api/health` until HTTP `200` returns `"status": "ok"`, `"database_connected": true`, `"frontend_bundle": "mounted"`.
5. **Claim Community Host:** Register the first account in the UI with the `STACKFORGE_OWNER_BOOTSTRAP_TOKEN` value (Render generates it; see the service's Environment tab) in the token field. That account becomes `OWNER` (`Host`). Signups are invite-only (`STACKFORGE_SIGNUP_MODE=invite_only`, the hosted default): every later account needs a community invite code created by an owner or admin.
