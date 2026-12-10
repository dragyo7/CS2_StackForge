# StackForge — Master Engineering & Production Roadmap Tracker

**Repository:** `D:\CS2_StackForge`  
**Branch:** `main`  
**Pre-Phase A Checkpoint:** `checkpoint/pre-phase-a-20261204` (`0c121f5`)  
**Phase A Baseline Commit:** `d897658`

---

## Status Legend
- `NOT STARTED`
- `IN PROGRESS`
- `BLOCKED`
- `IMPLEMENTED`
- `VERIFIED`

---

## Phase 0 — Independent Release Gate

| ID | Task | Status | Notes / Evidence |
|---|---|---|---|
| 0.1 | Reconcile independent reviewer (`f22b2f9f-9d12-42bd-9586-ad802b483615`) objections | `VERIFIED` | All 2 blockers, 3 warnings, 3 notes verified against `d897658` + closed residual `FinalizedLineup`/share-link redaction and streaming GSheet redirect checks |
| 0.2 | Verify Git integrity & `backend/stackforge.db` preservation | `VERIFIED` | `main` (`d897658`), checkpoint `0c121f5`, `backend/stackforge.db` untouched (`1806336` bytes, `2026-12-03 12:53:10 UTC`) |
| 0.3 | Security & privacy verification (RBAC, XSS, vault, proxy, XML, Docker non-root) | `VERIFIED` | Tested in `test_security_and_modes.py`, `test_stage_a2_reliability.py`, and `docker run --rm --entrypoint id` (`uid=999(stackforge)`) |
| 0.4 | Build, CI & SQLite/PostgreSQL 16 verification | `VERIFIED` | `pip check`, Ruff, Bandit, pip-audit, Pytest (`50/50`), `tsc`, Vitest (`8/8`), Vite build, Playwright+axe (`1/1`), live `postgres:16-alpine` smoke test |
| 0.5 | Publish `docs/RELEASE_READINESS_REPORT.md` | `VERIFIED` | Decision: `READY FOR NEXT PHASE` |

---

## Phase B — Product Completeness

| ID | Task | Status | Notes |
|---|---|---|---|
| B1 | Player intelligence pipeline (normalization, identity, individual/bulk refresh, rate limits, retries/backoff, freshness, missing-vs-zero, snapshots) | `VERIFIED` | Hardened `FaceitProvider`/`SteamProvider`/`CSWatchProvider` 429 retry/backoff & `retry_eligible`, added controlled concurrency (`Semaphore(3)`) in `refresh_all_players` |
| B2 | Matchmaking engine (normalized balanced inputs, sample size, uncertainty/confidence, deterministic, incomplete data fairness, random maps) | `VERIFIED` | Added `confidence_gap` team-uncertainty balancing in `engine.py` without penalizing incomplete individual players |
| B3 | Matchmaking explanations (natural CS2 language: balance, strengths, aim/utility, ratings, confidence/limitations, grouping rationale) | `VERIFIED` | Added `aim_utility_comparison`, `rating_comparison`, `confidence_summary`, `grouping_rationale` in `engine.py` & rendered in `MatchRoomView.tsx` |
| B4 | Community workflows (communities, membership/roles, invitations, availability, lobby, selection, teams, match completion, history, standings, permissions) | `VERIFIED` | Added `CommunityMembership`, `CommunityInvite`, `availability_status`, `community_service.py`, `CommunityHubView.tsx`, role/invite/availability APIs |
| B5 | Individual player refresh & UX (single refresh, progress, provider errors, stale/insufficient indicators, retry) | `VERIFIED` | Added per-provider chips, `failure_reason`, `Retry Failed` buttons, and stale/insufficient banners in `PlayerStatsView`, `PlayerRegistryView`, `MatchRoomView` |
| B6 | Phase B verification & `docs/PHASE_B_PRODUCT_COMPLETION_REPORT.md` | `VERIFIED` | Pytest `53/53`, Ruff/Bandit clean, `tsc` clean, Vitest `8/8`, Vite build clean, Playwright+axe `1/1` across all 8 views |

---

## Phase C — Advanced CS2 Intelligence

| ID | Task | Status | Notes |
|---|---|---|---|
| C1 | Map-specific player intelligence (map stats, win rates, combat, sample size, confidence; no forced map pick) | `VERIFIED` | `intelligence_service.py` (`compute_player_map_intelligence`, `<3` gating, Bayesian shrinkage) + `GET /api/players/{id}/intelligence` + `PlayerStatsView.tsx` |
| C2 | Player chemistry (historical shared matches, win/loss, consistency, sample/confidence, insights) | `VERIFIED` | `intelligence_service.py` (`compute_community_chemistry`, `<3` gating, `VOIDED` excluded) + `GET /api/community/chemistry` + `CommunityHubView.tsx` |
| C3 | Private community Elo (separate community ratings, result updates, confidence, duplicate/tamper protection, moderator controls, migration plan approval gate) | `VERIFIED` | `match_result_service.py` (`0-0` 422, duplicate 409, moderator void/adjust, chronological Elo/confidence/tiers) + zero live DB mutation + `docs/PHASE_C_MIGRATION_PLAN.md` |
| C4 | Match history & MVPs (completed records, compositions, results, MVP, summaries, progression) | `VERIFIED` | `POST /api/rooms/{id}/player-stats`, `GET /api/community/matches`, deterministic scoreboard MVP (`None` when absent), progression timeline |
| C5 | Demo analysis evaluation & safe isolated implementation (Awpy/demoparser2 eval, licensing, perf, validation, sandboxed worker) | `VERIFIED` | `demo_service.py` (`PBDEMS2`, bounded `.bz2`, SHA-256, `ProcessPoolExecutor(1)`, honest `PARSER_NOT_INSTALLED`) + `POST /api/demos/analyze`; parser pip install held for approval |
| C6 | Phase C verification & `docs/PHASE_C_ADVANCED_INTELLIGENCE_REPORT.md` | `VERIFIED` | Pytest `55/55`, Ruff/Bandit clean, `tsc` clean, Vitest `8/8`, Vite build clean, Playwright+axe `1/1` |

---

## Phase D — Deployment and Operations

| ID | Task | Status | Notes |
|---|---|---|---|
| D1 | Production architecture review & diagram | `VERIFIED` | Documented production container + Postgres 16 architecture in `docs/DEPLOYMENT.md` & `docs/ARCHITECTURE.md` |
| D2 | Docker & deployment hardening + fresh deployment test | `VERIFIED` | Added `.dockerignore`, `STACKFORGE_STRICT_ENV`/`STACKFORGE_VAULT_KEY` checks, security headers, non-root `uid=999`, verified `stackforge:phase-d-verify` build |
| D3 | Monitoring & observability (availability, latency, DB health, provider failures, refresh queues, matchmaking, auth failures, exceptions) | `VERIFIED` | Created `telemetry_service.py`, HTTP middleware + structured JSON logs, `GET /api/ops/metrics`, surfaced in `OpsAndSettingsView.tsx` |
| D4 | Backups & recovery documentation + isolated restore test | `VERIFIED` | Created `scripts/backup_db.py` & `scripts/restore_db.py` (online SQLite `.backup()`, SHA-256 manifest, Fernet `--encrypt`), verified in `test_phase_d_ops.py` |
| D5 | Rate limiting & abuse protection across sensitive endpoints | `VERIFIED` | Added rate limits on invite redeem, room generate/regenerate, and Elo adjustment; verified 429 enforcement in `test_phase_d_ops.py` |
| D6 | Production documentation (`DEPLOYMENT.md`, `OPERATIONS.md`, `BACKUP_AND_RECOVERY.md`, `SECURITY_HARDENING.md`, `PRODUCTION_READINESS_REPORT.md`) | `VERIFIED` | All 5 operational & security guides created/updated; verdict set honestly to `STAGING READY` |
| D7 | Clean deployment verification | `VERIFIED` | Live Docker + PostgreSQL 16 deploy check (`DOCKER_DEPLOY_VERIFIED`), graceful `SIGTERM` stop (`rc=0`), restart persistence confirmed |

---

## Phase E & Upgrade Releases (PRs #1 – #7) — Shipped v1

| ID | Task | Status | Notes / Evidence |
|---|---|---|---|
| **Phase E** | Staging audit remediation (`test_phase_e_remediation.py`) | `VERIFIED` | Community-scoped RBAC, closed `PRIVATE`/`HOST_ONLY` leaks, Steam OpenID verification, void/reopen state reconciliation, fail-closed backups, thread-safe rate limiting |
| **Upgrade 1** | Phase 0 security & CI (`e515632`, `8846f49`) | `VERIFIED` | Invite-only hosted signup with bootstrap token, HttpOnly cookie + CSRF sessions, `cache` in Active Duty pool, DB untracked from git, CI workflow |
| **Upgrade 2** | Leetify compliance (`4f22597`, `test_leetify_retention.py`) | `VERIFIED` | 8-hour retention sweep (`leetify_retention.py`), required attribution component, `STACKFORGE_LEETIFY_IN_BALANCER` opt-out |
| **Upgrade 3** | Outcome ratings (`5bba74d`, `test_outcome_rating.py`) | `VERIFIED` | OpenSkill Plackett-Luce (`margin=3`), cold-start strength seeding, win-probability balancer hook, rolling-origin Brier/log-loss backtest |
| **Upgrade 4** | Demo pipeline (`252cc40`, `test_demo_pipeline.py`) | `VERIFIED` | Manual + MatchZy auto-upload (`/api/demos/matchzy`), isolated `awpy 3.4` worker parsing, first-party demo stats preferred by balancer |
| **Upgrade 5** | Growth module (`3621216`, `test_growth_module.py`) | `VERIFIED` | Sample-gated (`40+` rounds) findings, correlation-weighted single-focus weekly plans, free drills, progress trends, positive-only commendations |
| **Release** | Ready-for-anyone release & visual README (`02fe47b`, `f1f4de1`, `e0a17a8`) | `VERIFIED` | MIT `LICENSE`, loopback-only `LOCAL` bypass, `STACKFORGE_REQUIRE_AUTH=1` in Docker, `awpy` analyzer fallback, Playwright E2E across all tabs; `90` backend + `8` frontend + `1` E2E passing |

---

## Future Roadmap (What Can Be Added Next)

| Phase / Item | Status | Planned Scope |
|---|---|---|
| **Phase 4: Tick-level mechanics & WPA** | `NOT STARTED` | Counter-strafe %, time-to-damage, crosshair placement angle, and round win-probability added (WPA) model trained on stored community demos |
| **Phase 5: Grounded AI coach** | `NOT STARTED` | Optional BYO-key LLM layer that orders/explains deterministic Growth plans with strict numeric verification against computed stats |
| **Operations & Scale Backlog** | `NOT STARTED` | Live MatchZy server test, live Render + Neon deployment test, S3/R2 object storage for raw `.dem` files (replacing ephemeral Render disk), Discord webhook for finalized lineups, deeper Playwright coverage for hosted signup/Growth flows |

---

## Change & Verification Log

- **2026-12-04 (Phase 0 Release Gate):**
  - **Files changed:** `backend/app/services/room_service.py`, `backend/app/services/import_service.py`, `backend/app/services/player_service.py`, `backend/app/routes/platform.py`, `backend/tests/test_security_and_modes.py`, `backend/tests/test_stage_a2_reliability.py`, `docs/RELEASE_READINESS_REPORT.md`, `docs/MASTER_ROADMAP.md`.
  - **Tests verified:** Ruff pass, Bandit `0` issues, `pip check` pass, `pip-audit` `0` CVEs, Pytest `50/50` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass, Docker `uid=999(stackforge)`, PostgreSQL 16 live smoke pass.
  - **Dependencies introduced:** None.

- **2026-12-04 (Phase C Advanced CS2 Intelligence):**
  - **Files changed:** `backend/app/services/{intelligence_service,demo_service,match_result_service}.py`, `backend/app/routes/{players,rooms,platform}.py`, `backend/app/schemas.py`, `backend/tests/test_phase_c_intelligence.py`, `frontend/src/{types,api}.ts`, `frontend/src/components/{PlayerStatsView,MatchRoomView,CommunityHubView}.tsx`, `docs/{PHASE_C_MIGRATION_PLAN,PHASE_C_ADVANCED_INTELLIGENCE_REPORT,MASTER_ROADMAP}.md`.
  - **Tests verified:** Ruff pass, Bandit `0` issues, Pytest `55/55` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass.
  - **Dependencies introduced:** None (optional `demoparser2` install documented and held for approval; zero DB schema migration executed).

- **2026-12-04 (Phase D Deployment & Operations):**
  - **Files changed:** `.dockerignore`, `backend/.env.example`, `backend/pyproject.toml`, `backend/app/{config,main}.py`, `backend/app/services/{ops_service,telemetry_service}.py`, `backend/app/routes/{platform,rooms}.py`, `backend/scripts/{__init__,backup_db,restore_db}.py`, `backend/tests/test_phase_d_ops.py`, `frontend/src/types.ts`, `frontend/src/components/{CommunityHubView,OpsAndSettingsView}.tsx`, `docs/{DEPLOYMENT,OPERATIONS,BACKUP_AND_RECOVERY,SECURITY_HARDENING,PRODUCTION_READINESS_REPORT,MASTER_ROADMAP}.md`.
  - **Tests verified:** Ruff pass (`app tests scripts`), Bandit `0` issues, `pip check` pass, `pip-audit` `0` CVEs, Pytest `58/58` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass, Docker + PostgreSQL 16 deployment/persistence/graceful-stop verified (`DOCKER_DEPLOY_VERIFIED`).
  - **Dependencies introduced:** None.
  - **Decisions requiring approval:** Pending before Phase C3 schema migration plan and Phase C5 demo parser dependency install.

- **2026-12-04 (Phase B Product Completeness):**
  - **Files changed:** `backend/app/providers/{external,steam,cswatch}.py`, `backend/app/models.py`, `backend/app/migrations.py`, `backend/app/schemas.py`, `backend/app/services/{player_service,auth_service,community_service}.py`, `backend/app/routes/{platform,players,rooms}.py`, `backend/app/optimizer/{normalizer,engine}.py`, `backend/tests/{test_provider_contracts,test_phase_b_completeness}.py`, `frontend/src/{types,api,App}.ts*`, `frontend/src/components/{CommunityHubView,LandingAuthView,MatchRoomView,PlayerRegistryView,PlayerStatsView}.tsx`, `frontend/src/__tests__/api.test.ts`, `frontend/tests/e2e/smoke.spec.ts`, `docs/PHASE_B_PRODUCT_COMPLETION_REPORT.md`, `docs/MASTER_ROADMAP.md`.
  - **Tests verified:** Ruff pass, Bandit `0` issues, Pytest `53/53` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass across all 8 views.
  - **Dependencies introduced:** None.

- **2026-12-04 (Phase C Advanced CS2 Intelligence):**
  - **Files changed:** `backend/app/services/{intelligence_service,demo_service,match_result_service}.py`, `backend/app/routes/{players,rooms,platform}.py`, `backend/app/schemas.py`, `backend/tests/test_phase_c_intelligence.py`, `frontend/src/{types,api}.ts`, `frontend/src/components/{PlayerStatsView,MatchRoomView,CommunityHubView}.tsx`, `docs/{PHASE_C_MIGRATION_PLAN,PHASE_C_ADVANCED_INTELLIGENCE_REPORT,MASTER_ROADMAP}.md`.
  - **Tests verified:** Ruff pass, Bandit `0` issues, Pytest `55/55` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass.
  - **Dependencies introduced:** None (optional `demoparser2` install documented and held for approval; zero DB schema migration executed).

- **2026-12-04 (Phase D Deployment & Operations):**
  - **Files changed:** `.dockerignore`, `backend/.env.example`, `backend/pyproject.toml`, `backend/app/{config,main}.py`, `backend/app/services/{ops_service,telemetry_service}.py`, `backend/app/routes/{platform,rooms}.py`, `backend/scripts/{__init__,backup_db,restore_db}.py`, `backend/tests/test_phase_d_ops.py`, `frontend/src/types.ts`, `frontend/src/components/{CommunityHubView,OpsAndSettingsView}.tsx`, `docs/{DEPLOYMENT,OPERATIONS,BACKUP_AND_RECOVERY,SECURITY_HARDENING,PRODUCTION_READINESS_REPORT,MASTER_ROADMAP}.md`.
  - **Tests verified:** Ruff pass (`app tests scripts`), Bandit `0` issues, `pip check` pass, `pip-audit` `0` CVEs, Pytest `58/58` pass, `tsc` `0` errors, Vitest `8/8` pass, Vite build pass, Playwright + axe-core `1/1` pass, Docker + PostgreSQL 16 deployment/persistence/graceful-stop verified (`DOCKER_DEPLOY_VERIFIED`).
  - **Dependencies introduced:** None.
