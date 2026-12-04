# StackForge Operations, Launcher, Backups & Troubleshooting

---

## 1. Local Windows Launcher (`Start-StackForge.ps1` / `.bat`)

- **Default V2 Ports:** Backend `127.0.0.1:8001` (`uvicorn app.main:app`) · Frontend `127.0.0.1:5174` (`vite --strictPort`, `VITE_API_TARGET=http://127.0.0.1:8001`).
- **Process Ownership Safety:** Managed child PIDs are written to gitignored `.stackforge-pids.json` (`managed: true`). `-Stop` terminates *only* verified StackForge-owned `uvicorn`/`vite` processes; unrelated listeners on port `8001` or `5174` are reported and never killed.
- **Flags:** `-Stop`, `-NoBrowser`, `-BackendPort <port>`, `-FrontendPort <port>`.
- **Logs:** Written to gitignored `logs/backend.{out,err}.log` and `logs/frontend.{out,err}.log`.

---

## 2. Runtime Modes & Free Cloud Deployment (Render + Neon PostgreSQL)

### Runtime Modes (`STACKFORGE_RUNTIME_MODE`)
- **`LOCAL` (Default on Windows):** Uses local `backend/stackforge.db` (SQLite), Windows DPAPI vault, local `asyncio` scheduler (`scheduler: active`), and `local_dev_host` convenience unless `STACKFORGE_REQUIRE_AUTH=1`.
- **`HOSTED_FREE` (Default on Render):** Requires external PostgreSQL (`DATABASE_URL`), enforces authentication & RBAC on all private/mutation routes (`auth_required: true`), disables continuous background scheduler loops (`disabled_in_hosted_free`) in favor of request-driven TTL refreshes, and uses environment variables for secrets.

### Render Free + Neon Free Limits & Setup
- **Verified Platform Quotas (Dec 2026):**
  - **Render Free Web Service:** `750` workspace instance hours/month, **ephemeral disk** (resets on deploy/sleep), spins down after `15` minutes of inactivity (~50s–60s cold start). Render Free PostgreSQL expires after **30 days**.
  - **Neon Free PostgreSQL:** `1 GB` project storage, `100 CU-hours/month`, up to `2 CU` compute; scales to zero after `5` minutes of inactivity and auto-wakes on next query without 30-day deletion.
- **How StackForge runs on Render + Neon (`Dockerfile` + `render.yaml`):**
  1. Multi-stage [Dockerfile](file:///d:/CS2_StackForge/Dockerfile) builds `frontend/dist` (`npm run build`) and installs `backend/requirements.txt` on `python:3.12.10-slim`.
  2. `backend/app/main.py` serves both `/api/*` and built `frontend/dist` SPA on `$PORT` (`0.0.0.0`).
  3. `config.py` & `database.py` normalize `postgres://` / `postgresql://` URIs to `postgresql+psycopg://` with `pool_pre_ping=True`, and `migrations.py` runs dialect-safe schema creation on startup.
- **Migrating Existing Local 16-Player SQLite DB → Neon PostgreSQL:**
  Run the tested transactional exporter before opening the hosted URL:
  ```powershell
  cd D:\CS2_StackForge\backend
  .\.venv\Scripts\python.exe -m app.migrate_db --source sqlite:///./stackforge.db --target "postgresql://<NEON_URI>?sslmode=require"
  ```
- **Render Deploy Steps:**
  1. Create a free PostgreSQL database on Neon (`https://neon.tech`) and copy its pooled `postgresql://...` URI.
  2. Export your local 16-player DB cleanly with `python -m app.migrate_db ...` (optional).
  3. In Render Dashboard, choose **New -> Blueprint** pointing to the GitHub repo ([render.yaml](file:///d:/CS2_StackForge/render.yaml)).
  4. Set `DATABASE_URL` (and optional `STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY`) in Render Environment Variables, then wait for `/api/health` (`status: "ok"`, `runtime_mode: "HOSTED_FREE"`, `frontend_bundle: "mounted"`). The very first user who signs up via the UI becomes community `OWNER`; subsequent signups default to `MEMBER`.

---

## 3. Deployment Secrets & Security Controls

### Server-Side Secret Vault
- On Windows local dev, optional API keys (`STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY`) live in gitignored `backend/.env` or Windows DPAPI (`.stackforge_secrets.dpapi.json`).
- **On Linux containers (Render):** Set keys via platform Environment Variables (`persistent=True`). Saving keys through the UI file vault on an ephemeral Linux container writes to temporary disk only (`env_recommended=true`).
- Keys are never stored inside SQLite/Postgres, never logged or returned in plaintext (`GET /api/settings/credentials` exposes `configured: bool` and masked `****1234` hints only), and never bundled into `frontend/`.

### Operational Security Controls
- Community data (`notes`, ratings snapshot views, community standings, trust reports/watchlist) stays scoped by `community_id`.
- `.env`, `*.dpapi.json`, `.stackforge-pids.json`, and `logs/` remain gitignored; temporary test DBs should stay in system temp directories via `DATABASE_URL`.
- **Future / Optional `.dem` Uploads (`demo_service.py` + `POST /api/demos/analyze`):** Enforces `<= 250 MB` limit (`413`), Source 2 `PBDEMS2` header validation (`422` for invalid or Source 1 demos), SHA-256 checksums, filename sanitization, and `ProcessPoolExecutor(max_workers=1)`, returning honest `PARSER_NOT_INSTALLED` when no optional CS2 demo parser package is installed.

---

## 3. Runtime Scheduler & `Ops & Keys` Telemetry

- **Freshness Coordinator (`refresh_coordinator.py`):** Per-player/provider single-flight locks and cache TTLs (`steam_profile`: `900s`, `steam_bans`: `900s`, `leetify`: `1800s`, `faceit`: `1800s`, `cswatch`: `3600s` with `25 req/min` sliding cap).
- **In-Process Asyncio Scheduler (`scheduler.py`):** Uses Python standard-library `asyncio` (no external scheduler package), runs startup and periodic `86400s` stale sweeps, disables cleanly when `STACKFORGE_DISABLE_SCHEDULER=1` or `"pytest" in sys.modules`, and reports state via `GET /api/health`.
- **`Ops & Keys` (`GET /api/ops/overview`) & Metrics (`GET /api/ops/metrics`):** Surfaces honest per-provider health (`HEALTHY`, `PARTIAL_COVERAGE`, `NOT_CONFIGURED`, `DEGRADED`), rate-limit/private counts, stale/insufficient players, DPAPI/Fernet key status, and live HTTP telemetry (`total_requests`, `p50`/`p95`/`max` latency ms, `auth_failures`, `rate_limited_hits`, `server_errors`, and matchmaking generation counts via structured JSON logging in `telemetry_service.py`).

---

## 4. Troubleshooting, Failure Recovery & SQLite Backups

| Issue / Failure | Runtime Behaviour & Troubleshooting Action |
|---|---|
| **Port `8001` or `5174` occupied** | Re-run with custom ports, e.g. `.\Start-StackForge.ps1 -BackendPort 8011 -FrontendPort 5184`. |
| **Missing `.venv` or `node_modules`** | Recreate backend `.venv` on `Python 3.12.10` (`pip install -r backend\requirements-dev.txt`) or run `npm install` in `frontend/`. |
| **Steam Community / Web API errors** | Preserves cached persona/avatar; missing `STEAM_API_KEY` reports `NOT_CONFIGURED` cleanly without blocking Match Room flows. |
| **Leetify `429` or private profile** | Bounded `Retry-After <= 5s` (max 3 attempts); profile-only success when `/matches` fails stores `PARTIAL`; missing fields stay `None`. |
| **FACEIT `NOT_CONFIGURED` / `429`** | Falls back safely without blocking; Steam-linked FACEIT ELO/level still ingests via Leetify when exposed. |
| **CSWatch `UNKNOWN` / `STALE` / `>=25/min`** | Maps explicitly to `UNKNOWN`, `STALE` (preserving current convictions vs >24h Steam cache), or `RATE_LIMITED`. |
| **SQLite backups & migrations** | Use `python -m scripts.backup_db` (SQLite online `.backup()` API + SHA-256 manifest + optional Fernet `--encrypt`) and `python -m scripts.restore_db` (checksum & overwrite safety gates). Never overwrite live `backend/stackforge.db` while running. Startup `run_migrations()` executes idempotent additive DDL preserving legacy rows. |

---

## 5. Rollback & Release Checklist

1. **Database safety:** Back up `backend/stackforge.db` before schema changes; keep migrations strictly additive (never drop legacy columns such as `manual_rating`).
2. **Code rollback:** Revert application commits via `git` cleanly — additive SQLite schema remains backwards-compatible.
3. **Release verification gate:**
   - Run `pip check` and `pytest -v` in `backend/` (`0` failures).
   - Run `npm run build` inside `frontend/`.
   - Confirm secret hygiene (`git status`, `.gitignore`) and review [Integrations Compliance](INTEGRATIONS.md) before any shared/public hosting (CSWatch remains `CLARIFICATION_REQUIRED`).
