# StackForge Development Guide, Dependencies & Testing

---

## 1. Supported Environment Baseline

| Layer | Manifests | Verified Baseline |
|---|---|---|
| **Backend Python** | `backend/requirements.txt` (runtime)<br>`backend/requirements-dev.txt` (test/dev)<br>`backend/pyproject.toml` | **`Python 3.12.10`** documented baseline (`requires-python = ">=3.11"`; verified in `Python 3.12` and `3.13` venvs) |
| **Frontend Node** | `frontend/package.json`<br>`frontend/package-lock.json` | **`Node.js 24`** (`React 18.3.1`, `TypeScript 5.6.3`, `Vite 5.4.21`, `lucide-react 0.460.0`) |
| **Container (Optional)** | `Dockerfile`, `render.yaml` | **Docker** multi-stage build (`node:24-slim` + `python:3.12.10-slim`), optional **PostgreSQL 16+** (e.g. Neon) for hosted mode |

---

## 2. Requirements & Audited Python Dependencies (`backend/requirements*.txt`)

### System & Optional External Requirements
- **Required for local native run:** Python `>=3.11` (3.12 recommended) and Node.js `24`.
- **Required for container run only:** Docker (no local Python or Node install needed).
- **Optional external keys:** `STEAM_API_KEY` (vanity URL resolution + Valve `GetPlayerBans`), `FACEIT_API_KEY` (FACEIT ELO/level), `LEETIFY_API_KEY` (higher Leetify rate limits). Everything works keyless with demo data, `.dem` uploads, Steam XML, keyless Leetify (rate-limited), and CSWatch (25 req/min).
- **Optional live game server integration:** MatchZy CS2 server configured to POST demos to `/api/demos/matchzy` with `STACKFORGE_DEMO_UPLOAD_TOKEN`.

### `backend/requirements.txt` (Direct Runtime Dependencies)
- `awpy==3.4.0` — Rust/Polars-backed CS2 Source 2 `.dem` parser (`ADR`, `KAST`, opening duels, 5.25s trades, utility, clutches)
- `cryptography==51.0.0` — Fernet AEAD encryption for Linux/container secret vault and encrypted DB backups
- `defusedxml==0.7.1` — XXE-safe parsing of Steam Community `?xml=1` profile feeds
- `fastapi==0.165.0` — REST API framework & OpenAPI schemas
- `httpx==0.28.1` — Async external provider HTTP client (`TestClient` test transport support)
- `openpyxl==3.1.5` — `.xlsx` spreadsheet import parsing (`import_service.py`)
- `openskill==6.2.0` — Plackett-Luce Bayesian team ratings with round-margin scoring
- `psycopg[binary]==3.3.9` — PostgreSQL v3 driver for hosted deployments (`postgres://` / `postgresql://`)
- `pydantic==2.14.4` — Typed configuration and request/response validation
- `python-multipart==0.0.34` — FastAPI multipart `UploadFile` / `Form` parsing (`routes/platform.py`, `routes/demos.py`)
- `SQLAlchemy==2.1.9` — ORM models and dialect-neutral SQLite/PostgreSQL schema management
- `uvicorn[standard]==0.54.0` — ASGI runtime server used by the launcher and manual startup

### `backend/requirements-dev.txt`
- `-r requirements.txt` plus `pytest`, `ruff`, `bandit`, and `pip-audit` (installed for CI/dev checks).

### Scheduler Implementation Note
- **`APScheduler` (or any external job scheduler library) is NOT used or required.** Periodic stale-player sweeps in `backend/app/services/scheduler.py` use Python standard-library `asyncio` tasks (`asyncio.Task`, `asyncio.sleep`, `asyncio.create_task`).

---

## 3. How to Run Locally & Fast

### Fastest Path 1: Windows One-Click Launcher (`Start-StackForge.bat`)
```powershell
# From repo root: boots backend :8001 + frontend :5174 and opens the browser
.\Start-StackForge.bat

# Headless / custom ports / clean stop
.\Start-StackForge.bat -NoBrowser
.\Start-StackForge.bat -BackendPort 8011 -FrontendPort 5184
.\Start-StackForge.bat -Stop
```

### Fastest Path 2: Single-Container Docker (Zero Local Python/Node Setup)
```bash
docker build -t stackforge .
docker run -d --name stackforge -p 8001:8001 -v stackforge-data:/app/data \
  -e STACKFORGE_OWNER_BOOTSTRAP_TOKEN=pick-a-long-secret \
  stackforge
```
Open `http://localhost:8001` and sign up using the bootstrap token as your invite code to become `OWNER`.

### Fastest Path 3: Manual Two-Terminal Dev Setup (macOS / Linux / Windows)

#### Backend (`http://127.0.0.1:8001`)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # macOS/Linux: .venv/bin/pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

#### Frontend (`http://127.0.0.1:5174/`)

```powershell
cd frontend
npm ci
$env:VITE_API_TARGET = "http://127.0.0.1:8001"   # macOS/Linux: export VITE_API_TARGET=http://127.0.0.1:8001
npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

> **Tip for first-time testing:** Click **Match Room → Load Demo 10 & Fill** to test team generation, swaps, locks, and explanations immediately with zero API keys.

---

## 4. Testing, Build Commands & Triage

### Standard Verification Commands

```powershell
# 1. Backend lint, SAST, dependency check, and full test suite (90 tests)
cd backend
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m bandit -r app scripts -c pyproject.toml -q
.\.venv\Scripts\python.exe -m pytest -q

# 2. Frontend typecheck, Vitest unit tests (8 tests), Vite build, and Playwright E2E + axe-core
cd ..\frontend
npx tsc --noEmit --noUnusedLocals
npm test
npm run build
npm run test:e2e
```

> **Note:** When running ad-hoc `python -c "from app.main import app"` checks outside `backend/`, set `DATABASE_URL` to a temporary SQLite path so SQLAlchemy never initializes an unwanted `stackforge.db` in the working directory.

### Implemented Backend Suites (`backend/tests/`)
- `test_providers.py` — provider `NOT_CONFIGURED` / `NOT_LINKED` fail-safe checks.
- `test_identity_and_cards.py` — `SteamID64` deduplication, append-only `PlayerAlias` lookup, cache retention on provider outage, additive `run_migrations()`, and `card_rules_v1` sample thresholds.
- `test_optimizer.py` — `norm_v2` missing-unknown handling, 126 unique partitions, deterministic seed repeatability, hard constraints, and regeneration exhaustion.
- `test_api_workflow.py` — full match-room flow (`create -> fill 10 -> preflight -> generate -> swap -> lock/regenerate -> restore -> finalize -> share`).
- `test_onboarding_and_cs2_explanations.py` — duplicate prevention, CSWatch flag isolation, and CS2-native explanation checks.
- `test_platform_evolution.py` — CSV/XLSX/Google Sheet import, identity resolver, separated watchlist reviews, and auth sessions.
- `test_player_intelligence_v2.py` — individual refresh scoping, removal of `manual_rating` from team balancing, Leetify `429` backoff, and DPAPI/Ops telemetry.
- `test_pipeline_validation.py` — canonical metric bounds, `positioning_rating` + `traded_deaths_pct` lineage, post-match results (`RESULT_RECORDED`, `/api/standings/community`), scheduler active-state behavior, and CSWatch `UNKNOWN`/`STALE`/`FLAGGED` + separate Steam vs conviction freshness semantics.

### Bug Triage Checklist
Record for every bug fix: (1) reproduction steps, (2) expected vs actual state/snapshots, (3) root cause & new regression test in `backend/tests/`, and (4) confirmation of safe migration/rollback behavior.
