# StackForge — Final Staging Acceptance Audit Report

**Repository:** `D:\CS2_StackForge`  
**Audit Mode:** Independent Read-Only Inspection & Verification (zero application code, dependency, database, or Git history modifications)  
**Audited Commit (`HEAD`):** `c442f8c` (`main`)  
**Pre-Phase A Checkpoint:** `0c121f5` (`checkpoint/pre-phase-a-20261204`)

## 1. Overall Verdict

**`STAGING READY WITH CONDITIONS`**

All core backend, frontend, matchmaking, provider-resilience, observability, backup/restore, and containerized PostgreSQL 16 workflows function end-to-end and passed clean-room container deployment verification (`DOCKER_DEPLOY_VERIFIED`). However, direct code inspection and live test execution during this audit identified concrete multi-community RBAC, `HOST_ONLY`/`PRIVATE` redaction edge cases, a flaky test condition (`test_phase_b_completeness.py:109`), backup-restore hardening gaps, demo-worker portability defects, and a `pip-audit` execution timeout during this audit re-run that qualify staging acceptance prior to production cutover.

---

## 2. Git Integrity

| Check | Command / Evidence | Result |
|---|---|---|
| Current branch | `git branch --show-current` | `main` (`PASS`) |
| Checkpoint ref | `git show-ref --verify refs/heads/checkpoint/pre-phase-a-20261204` | `0c121f585b4781a6aa4e9faaa2ffe454b60e384a` (`PASS`) |
| Commit sequence | `git log -n 8 --oneline --decorate` | `0c121f5` (checkpoint) -> `d897658` (Phase A) -> `1715270` (Phase 0) -> `57221b3` (Phase B) -> `b0a78a6` (Phase C) -> `c442f8c` (Phase D) (`PASS`) |
| Working tree | `git status --short` | `M backend/stackforge.db` only (prior to adding this report) (`PASS`) |
| Tracked secrets/env/db | `git ls-files "*.env*" "*.db*" "*.dpapi*" "*secret*"` | Only `backend/.env.example`, `backend/app/services/secrets_service.py`, and pre-existing `backend/stackforge.db`; `.env`, `*.dpapi.json`, and `*.bak` remain gitignored (`PASS`) |
| Local SQLite integrity | Read-only Python `sqlite3` check (`mode=ro`) | `PRAGMA integrity_check: ok`, `players: 17`, file size `1843200` bytes (`LastWriteTimeUtc: 04-12-2026 04:41:34`) — uncommitted and excluded from all Phase A–D commits |

---

## 3. Phase-by-Phase Acceptance Matrix

| Phase | Scope / Feature | Classification | Key Source Files & Tests Verified | Audit Notes / Conditions |
|---|---|---|---|---|
| **0 / A** | Release gate, SSRF redirect guard, login offloading, DPAPI/Fernet vault, XML entity guard, trusted proxy | `VERIFIED` | [auth_service.py](file:///d:/CS2_StackForge/backend/app/services/auth_service.py), [import_service.py](file:///d:/CS2_StackForge/backend/app/services/import_service.py), [secrets_service.py](file:///d:/CS2_StackForge/backend/app/services/secrets_service.py), [test_security_and_modes.py](file:///d:/CS2_StackForge/backend/tests/test_security_and_modes.py), [test_stage_a2_reliability.py](file:///d:/CS2_StackForge/backend/tests/test_stage_a2_reliability.py) | Working and verified; `import_service.parse_xlsx_bytes` lacks malformed-zip try/except (`500` on invalid XLSX); rate-limit dicts lack `threading.Lock()`. |
| **B1** | Provider normalization, SteamID64 resolution, alias tracking, 429 retry/backoff, bulk concurrency | `PARTIALLY VERIFIED` | [external.py](file:///d:/CS2_StackForge/backend/app/providers/external.py), [steam.py](file:///d:/CS2_StackForge/backend/app/providers/steam.py), [cswatch.py](file:///d:/CS2_StackForge/backend/app/providers/cswatch.py), [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py), [test_phase_b_completeness.py](file:///d:/CS2_StackForge/backend/tests/test_phase_b_completeness.py) | Core retry/concurrency works; `test_b1` failed in 1st concurrent audit run due to flaky random UUID check (`if cpid.endswith("1")`) and passed on re-run. `SteamProvider`/`CSWatchProvider` lack HTTP 429 retry loops; Leetify `abs(val) > 0.5` (`normalizer.py:103`) mis-scales values inside `[-0.5, 0.5]`. |
| **B2 / B3** | Balanced matchmaking with incomplete/missing data, confidence gap, natural CS2 explanations | `VERIFIED` | [normalizer.py](file:///d:/CS2_StackForge/backend/app/optimizer/normalizer.py), [engine.py](file:///d:/CS2_StackForge/backend/app/optimizer/engine.py), [MatchRoomView.tsx](file:///d:/CS2_StackForge/frontend/src/components/MatchRoomView.tsx), [test_optimizer.py](file:///d:/CS2_StackForge/backend/tests/test_optimizer.py) | Verified deterministic 126-partition search, zero `manual_rating` leakage, CS2-language explanations; minor inconsistency between 7-map `INTERNAL_MAP_POOL` and 9-map `VALID_CS2_MAPS` (`de_train`, `de_vertigo`), and swaps omit `map_ratings`. |
| **B4 / B5** | Communities, invites, availability, individual refresh & provider UX | `PARTIALLY VERIFIED` | [community_service.py](file:///d:/CS2_StackForge/backend/app/services/community_service.py), [CommunityHubView.tsx](file:///d:/CS2_StackForge/frontend/src/components/CommunityHubView.tsx), [PlayerStatsView.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerStatsView.tsx) | UI/workflows work cleanly; RBAC enforces global `User.role` instead of community-scoped `CommunityMembership.role` (`auth_service.py:366`, `community_service.py:48`), `/auth/users` and `Player` records remain global across communities, and `redeem_invite_for_user` lacks row locking. |
| **C1 / C2** | Map-specific intelligence & duo chemistry (`<3` sample gating, no map picker) | `PARTIALLY VERIFIED` | [intelligence_service.py](file:///d:/CS2_StackForge/backend/app/services/intelligence_service.py), [players.py](file:///d:/CS2_StackForge/backend/app/routes/players.py), [rooms.py](file:///d:/CS2_StackForge/backend/app/routes/rooms.py), [test_phase_c_intelligence.py](file:///d:/CS2_StackForge/backend/tests/test_phase_c_intelligence.py) | `<3` gating & `VOIDED` exclusion verified; `/api/players/{id}/intelligence` still returns `chemistry` even when `maps`/`progression` are redacted for `HOST_ONLY` (`routes/players.py:138-142`). |
| **C3 / C4** | Separate Community Elo, duplicate/0-0 guard, voiding, match history, deterministic MVPs | `PARTIALLY VERIFIED` | [match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py), [PHASE_C_MIGRATION_PLAN.md](file:///d:/CS2_StackForge/docs/PHASE_C_MIGRATION_PLAN.md) | Tested end-to-end with zero live DB mutation; `void_match_result` leaves `room.status` unchanged (`reopen_room` still returns `409`), archived `PRIVATE` players expose `steam_id64` from snapshots (`match_result_service.py:445`), and scoreboard MVP submission has no frontend UI form yet. C3 migration remains `DEFERRED` (awaiting approval). |
| **C5** | Safe `.dem`/`.dem.bz2` validation, Source 2 check, isolated worker, `PARSER_NOT_INSTALLED` | `PARTIALLY VERIFIED` | [demo_service.py](file:///d:/CS2_StackForge/backend/app/services/demo_service.py), [platform.py](file:///d:/CS2_StackForge/backend/app/routes/platform.py) | Header/path/size validation and `PARSER_NOT_INSTALLED` verified (`parser_fn` tested); `platform.py:780` reads full upload into memory before check, `_run_demoparser2_in_worker` uses `NamedTemporaryFile(delete=True)` (unsafe on Windows), `"awpy"` branch is unimplemented, and decompression bomb (`>350 MB`) + worker pool paths are untested. `demoparser2` install remains `DEFERRED`. |
| **D1–D3** | Docker hardening, env validation, telemetry middleware, structured logs, `/api/ops/metrics` | `VERIFIED` | [Dockerfile](file:///d:/CS2_StackForge/Dockerfile), [.dockerignore](file:///d:/CS2_StackForge/.dockerignore), [config.py](file:///d:/CS2_StackForge/backend/app/config.py), [main.py](file:///d:/CS2_StackForge/backend/app/main.py), [telemetry_service.py](file:///d:/CS2_StackForge/backend/app/services/telemetry_service.py), [test_phase_d_ops.py](file:///d:/CS2_StackForge/backend/tests/test_phase_d_ops.py) | Built cleanly and verified in live Postgres 16 container (`uid=999`, security headers, latency metrics, `graceful_stop_rc: 0`). Minor notes: `route_counts` can grow on 404 scans; `backend/scripts/` is not copied into the Docker runtime image. |
| **D4** | Online SQLite backup, Fernet `--encrypt`, SHA-256 manifest, PostgreSQL snapshot | `PARTIALLY VERIFIED` | [backup_db.py](file:///d:/CS2_StackForge/backend/scripts/backup_db.py), [restore_db.py](file:///d:/CS2_StackForge/backend/scripts/restore_db.py), [BACKUP_AND_RECOVERY.md](file:///d:/CS2_StackForge/docs/BACKUP_AND_RECOVERY.md) | SQLite backup, tamper rejection, overwrite guard, and encrypted restore verified by test; Postgres `--encrypt` is silently ignored (`backup_postgres_logical_snapshot`), `.json.gz` Postgres snapshots have no restore script yet, and `restore_sqlite_backup` skips checksum check if `.manifest.json` is missing. |
| **D5–D7** | Rate limiting, production docs & live clean-room Docker deployment check | `VERIFIED` | [DEPLOYMENT.md](file:///d:/CS2_StackForge/docs/DEPLOYMENT.md), [OPERATIONS.md](file:///d:/CS2_StackForge/docs/OPERATIONS.md), [SECURITY_HARDENING.md](file:///d:/CS2_StackForge/docs/SECURITY_HARDENING.md), `verify_docker_deploy.py` | Sensitive auth/invite/generate/elo/demo routes rate-limited (`429` verified in tests), though `identity/resolve`, `imports/*`, `trust/reports`, and `feedback` remain unthrottled. Clean Docker + Postgres 16 deployment verified live during this audit. |

---

## 4. Verified Checks & Actual Audit Outputs

All checks below were executed directly during this audit on commit `c442f8c`:

| Check | Exact Outcome Observed |
|---|---|
| `ruff check app tests scripts` | **PASS** — `All checks passed!` |
| `bandit -r app scripts -c pyproject.toml -q` | **PASS** — Exit `0` (clean) |
| `pip check` | **PASS** — `No broken requirements found.` |
| `pip-audit -r requirements.txt` | **TIMEOUT** — Timed out twice during audit re-run (`120s` and `90s` limits; no output). *(Note: an earlier pre-audit Phase D run returned `No known vulnerabilities found`, but vulnerability status could not be re-verified live during this audit window.)* |
| `pytest -v --tb=short` (combined concurrent run) | **FAILED / TIMEOUT (partial)** — Under simultaneous CPU load at `29%`, `test_b1_provider_retry_backoff_and_bulk_controlled_concurrency[asyncio]` **FAILED** (due to random-UUID crash bug in test line 109), and suite hit `120s` timeout at `test_c1_c2_c3_c4` (`151s` when run solo combined with Playwright/background CPU contention). |
| `pytest` (split non-overlapping clean batches) | **PASS (`35 + 23 = 58 passed`)** — Batch 1 (8 files): `35 passed, 1 warning in 12.41s`; Batch 2 (7 files, incl. Phase B/C/D): `23 passed, 1 warning in 48.53s`. |
| `npx tsc --noEmit --noUnusedLocals` | **PASS** — Exit `0` |
| `npm run test` (Vitest) | **PASS** — `Test Files 3 passed (3) \| Tests 8 passed (8)` |
| `npm run build` (Vite) | **PASS** — `✓ built in 11.32s` |
| `npx playwright test --reporter=list` | **PASS** — `1 passed (1.2m)` (UI navigation + `@axe-core/playwright`) |
| Clean Docker + Postgres 16 Deployment (`docker build` + `verify_docker_deploy.py`) | **PASS** — `DOCKER_DEPLOY_VERIFIED`: `container_id: uid=999(stackforge)`, `/api/health` (`HOSTED_FREE`, `postgresql`, `frontend_bundle: mounted`, `scheduler: inactive`), `10` seeded players & room persisted across container replacement, `graceful_stop_rc: 0` (0 tracebacks), `/api/ops/metrics` (`p95: 83.23ms`). Temporary image removed (`docker rmi stackforge:phase-d-verify`) afterward. |

---

## 5. Unresolved Defects & Limitations

### High / Important (Fix Before Multi-Community or Production Cutover)
1. **Cross-Community RBAC Coupling (`auth_service.py:366`, `community_service.py:48-57`):** `Principal.is_admin` / `is_owner` reads global `User.role` rather than `CommunityMembership.role` for the active `X-Community-Id`. Also `GET /api/auth/users` and `PATCH /api/auth/users/{user_id}/role` expose and mutate global accounts across communities, and global `Player` visibility fields can be mutated by admins in another community sharing the same `steam_id64`.
2. **Residual `HOST_ONLY` / `PRIVATE` Privacy Leaks:**
   - Archived/deactivated `PRIVATE` players expose `steam_id64` in community standings/matches ([match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py#L428-L455)).
   - `finalized_lineup.discord_text` ([room_service.py](file:///d:/CS2_StackForge/backend/app/services/room_service.py#L200)), `proposals[].explanation`, and `PlayerOut.provider_statuses` (`stats_visibility == "HOST_ONLY"`, [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py#L689)) are not filtered for `HOST_ONLY` viewers; `/api/players/{id}/intelligence` leaks `chemistry` when `maps` is restricted.
   - `PATCH /api/auth/me/steam` accepts unverified self-claimed SteamID64s without uniqueness checks, permitting impersonation of another member's availability.
3. **Flaky Bulk-Refresh Failure Test (`test_phase_b_completeness.py:109-134`):** `_fake_refresh` throws on random `cpid.endswith("1")` (~23% failure probability) while asserting `all(status == "SUCCESS")`, causing nondeterministic CI failures.

### Medium / Operational Limitations
4. **Match Room Void & Score-Correction State (`match_result_service.py:161, 215-234`):** Voiding a result does not reset `room.status` (blocking `reopen_room` with `409`), `record_match_player_stats` accepts stats for voided rooms, and UI corrections from `MatchRoomView.tsx` clear `demo_reference`. Scoreboard MVP upload has no frontend UI form yet.
5. **Rate-Limiting Thread Safety & Coverage (`auth_service.py:28-29, 131-166`):** In-memory rate-limit dicts lack `threading.Lock()` (single-process only), and `identity/resolve`, `imports/*`, `trust/reports`, `players` auto-refresh create, and proposal `feedback` lack throttling.
6. **Leetify Decimal/Percentage Scale Heuristic (`normalizer.py:103`, `external.py:533`):** `abs(val) > 0.5` misclassifies Leetify percentage-point ratings in `[-0.5, +0.5]`.
7. **Demo Parser Readiness (`demo_service.py:101-104`, `routes/platform.py:780`):** Windows `NamedTemporaryFile(delete=True)` causes `PermissionError` if `demoparser2` is enabled, `"awpy"` execution is unimplemented, `file.read()` buffers uploads before size/extension checks, and the container image returns `PARSER_NOT_INSTALLED`.
8. **Backup/Restore & CI Coverage (`backup_db.py`, `restore_db.py`, `ci.yml`):** `restore_sqlite_backup` fails open if `.manifest.json` is absent, writes to `target_db` before `PRAGMA integrity_check`, has no PostgreSQL `.json.gz` restore helper, and `--encrypt` is ignored for PostgreSQL snapshots. `.github/workflows/ci.yml` tests SQLite only and skips `backend/scripts/` in Ruff/Bandit. Also `route_counts` telemetry is unbounded on arbitrary 404 scans.

---

## 6. External Credential & Hosting Prerequisites

1. **Persistent PostgreSQL 16+ Database:** Set `DATABASE_URL` (e.g., Neon pooled URI `?sslmode=require`) and `STACKFORGE_RUNTIME_MODE=HOSTED_FREE` (ephemeral SQLite is blocked).
2. **Encryption & Proxy Secrets:** Set high-entropy `STACKFORGE_VAULT_KEY` (required when `STACKFORGE_STRICT_ENV=1` or saving/encrypting secrets in Linux containers) and `STACKFORGE_TRUSTED_PROXIES` / `CORS_ORIGINS`.
3. **Optional CS2 Provider Keys:** `STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY` (core features work keyless, with reduced quotas/GetPlayerBans disabled).

---

## 7. Production Cutover Blockers

1. Resolve cross-community RBAC (`Principal` effective role scoped to active `X-Community-Id`) and global `/api/auth/users` leakage before hosting multiple independent communities on one deployment.
2. Patch the residual `PRIVATE`/`HOST_ONLY` redactions in `match_result_service.py`, `room_service.py`, `player_service.py`, and `routes/players.py`, plus unverified `/api/auth/me/steam` claiming.
3. Re-verify `pip-audit -r requirements.txt` cleanly without network/DNS timeouts, fix the flaky UUID test in `test_phase_b_completeness.py:109`, and add `threading.Lock()` to in-memory rate-limit buckets.
4. Confirm CSWatch terms/API compliance (`docs/INTEGRATIONS.md`) before scaling public hosted usage.

---

## 8. Recommended Next Actions

1. Fix the Priority 1–3 cutover items above in a focused remediation patch (scoping RBAC to `CommunityMembership`, redacting archived `PRIVATE` snapshots + `discord_text` + `HOST_ONLY` provider summaries, resetting `room.status` on void, tightening `restore_db.py` checksum/staging safety, and replacing the flaky UUID condition in `test_phase_b_completeness.py`).
2. Decide on approval gates: keep deterministic Elo replay or approve [PHASE_C_MIGRATION_PLAN.md](file:///d:/CS2_StackForge/docs/PHASE_C_MIGRATION_PLAN.md); keep `PARSER_NOT_INSTALLED` or approve `demoparser2` (`pip install`) alongside streaming demo uploads and non-Windows/closed-handle temp file handling.
3. Re-run the full verification gate (including clean online `pip-audit`) on CI/staging before cutting over production DNS.
