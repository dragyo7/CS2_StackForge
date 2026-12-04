# StackForge — Phase A Controlled Engineering Remediation Report

**Repository:** `D:\CS2_StackForge`  
**Pre-Phase-A Checkpoint Branch:** `checkpoint/pre-phase-a-20261204` (`0c121f5`)  
**Source Audit:** [PROJECT_ARSENAL_AUDIT.md](file:///d:/CS2_StackForge/docs/PROJECT_ARSENAL_AUDIT.md)

## 1. Executive Summary

All four authorized Phase A remediation stages (Stages A1–A4) plus all post-implementation adversarial code review blockers and warnings have been implemented, verified, and validated without changing database schemas or disturbing `backend/stackforge.db` (`Length=1806336, LastWriteTimeUtc=03-12-2026 12:53:10`).

- **Stage A1 (Critical Correctness & Security):** Fixed `POST /api/auth/login` event-loop safety and threadpool execution, validated `TrustSignal` / `WatchlistEntry` / `Player` `source_url` and `steam_profile_url` schemes, enforced strict `MEMBER` vs `OWNER`/`ADMIN` visibility redaction across player lists, search queries, profiles, match room feedback/proposals, and standings, removed `b64:` reversible secret encoding in favor of Fernet AEAD on non-Windows hosts, enforced trusted proxy CIDRs for `X-Forwarded-*` headers, adopted `defusedxml.ElementTree` for Steam XML, hardened Google Sheets import URLs/redirects, and configured a non-root Docker runtime user (`stackforge`).
- **Stage A2 (Backend & Database Reliability):** Eliminated long-lived SQLAlchemy `Session` retention across external HTTP `await` boundaries via `request_db_session` and `open_session_scope` (including `get_current_principal`, async routes, `player_service.py`, `trust_service.py`, `identity_resolver.py`, and `scheduler.py`), batched N+1 queries in `room_service.list_rooms` and `_build_player_inputs`, fixed `retry_eligible` propagation, added column bounds truncation (`refresh_error[:255]`, `TrustSignal.summary[:400]`), removed the implicit CSWatch test bypass hack, and added `db.rollback()` + dynamic dialect reporting in `ops_service.py`.
- **Stage A3 (Automated Testing & CI):** Added `ruff`, `bandit`, and `pip-audit` (`backend/requirements-dev.txt`, `backend/pyproject.toml`), `backend/tests/conftest.py`, `httpx.MockTransport` provider contract tests (`backend/tests/test_provider_contracts.py`), Stage A2 reliability tests (`backend/tests/test_stage_a2_reliability.py`), `vitest` + Testing Library unit tests, Playwright + `@axe-core/playwright` E2E/a11y smoke tests, and `.github/workflows/ci.yml`.
- **Stage A4 (Frontend Reliability & Accessibility):** Added `ErrorBoundary`, fixed `App.tsx` concurrent `loading` race, keyed `<MatchRoomView key={activeRoom.id} />`, added `:focus-visible`, `tabular-nums`, accessible `--text-muted` / `--text-secondary` / link `#7dd3fc` contrast, responsive `@media (max-width: 640px)` rules, native `<button type="button" className="link-btn">` replacements for clickable `<div>`/`<strong>` elements, `<label htmlFor>` / `aria-label` attributes on all selects/inputs/icon buttons, `aria-current="page"`, and `role="alert"`.

---

## 2. Stage-by-Stage Change Inventory

### Stage A1 — Correctness & Security
- [platform.py](file:///d:/CS2_StackForge/backend/app/routes/platform.py): Converted `login` to `async def` offloading `login_user` and stale player lookup via `run_in_threadpool` without holding `Depends(get_db)`; locked `TrustReportRequest.category` to `COMMUNITY_REPORT`; checked `json.JSONDecodeError` -> `422` on `mapping_json`; enforced `MAX_IMPORT_BYTES` (5 MB) on uploads; removed unvalidated `/settings/credentials` label assumptions.
- [scheduler.py](file:///d:/CS2_StackForge/backend/app/services/scheduler.py): Guarded `asyncio.get_running_loop()` cleanly, added `schedule_stale_refresh_for_login_async`, and passed `session_factory=SessionLocal` without holding a session across awaits.
- [trust_service.py](file:///d:/CS2_StackForge/backend/app/services/trust_service.py): Added `sanitize_safe_http_url` & `_display_safe_url`; bounded `TrustSignal.summary[:400]` across `run_trust_check_for_player`, `add_community_trust_report`, and `review_watchlist_entry`.
- [secrets_service.py](file:///d:/CS2_StackForge/backend/app/services/secrets_service.py): Removed reversible `b64:` fallback; enforced `Fernet` encryption (`fernet:`) derived from `STACKFORGE_VAULT_KEY` on non-Windows hosts with `0o600` file permissions.
- [auth_service.py](file:///d:/CS2_StackForge/backend/app/services/auth_service.py): Added trusted proxy validation (`STACKFORGE_TRUSTED_PROXIES` and Render proxy CIDRs when `RENDER=true`) for `X-Forwarded-For` and `X-Forwarded-Proto`; per-`(ip, email)` login throttling and bounded rate-limit cleanup; removed `Depends(get_db)` from `get_current_principal` (now uses short-lived `request_db_session(request)`).
- [steam.py](file:///d:/CS2_StackForge/backend/app/providers/steam.py): Switched XML parsing to `defusedxml.ElementTree`.
- [Dockerfile](file:///d:/CS2_StackForge/Dockerfile): Added non-root `stackforge` system user and container directory ownership.

### Stage A2 — Backend & Database Reliability
- [database.py](file:///d:/CS2_StackForge/backend/app/database.py): Added `request_db_session` and `open_session_scope`.
- [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py): Split `refresh_player_profile` into Phase 1 short DB read -> Phase 2 async HTTP calls with zero open DB sessions -> Phase 3 atomic DB write; updated `create_player_with_resolution`, `refresh_all_players`, `bulk_import_players`, and `run_preflight_for_players` to support `session_factory`; fixed `retry_eligible=(True if ... else None)`; truncated `player.refresh_error[:255]`; removed the `steam_provider`/`cswatch_provider` bypass; redacted `PRIVATE` identity search queries for non-admins; enforced `viewer_is_admin` across visibility modes and validated `steam_profile_url` scheme.
- [room_service.py](file:///d:/CS2_StackForge/backend/app/services/room_service.py): Added `_assemble_room_out`, batched `list_rooms` queries (`FinalizedLineup`, `MatchResult`, `to_players_out_batch`), batched `PlayerStatSnapshot` loading in `_build_player_inputs`, passed `viewer_is_admin` through `add_feedback` (`routes/rooms.py`), and added `_redact_input_snapshot` on `ProposalOut` for `MEMBER` viewers.
- [match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py): Added `viewer_is_admin` redaction of `steam_id64` and `avatar_url` for `PRIVATE` players in `get_community_standings`.
- [identity_resolver.py](file:///d:/CS2_StackForge/backend/app/services/identity_resolver.py) & [import_service.py](file:///d:/CS2_StackForge/backend/app/services/import_service.py): Released DB sessions around external awaits; validated Google Sheets `https://docs.google.com`, integer `gid`, allowed redirect hosts, and 5 MB export limit.
- [ops_service.py](file:///d:/CS2_StackForge/backend/app/services/ops_service.py): Added `db.rollback()` on failing `SELECT 1` health checks and dynamic `"engine": "sqlite" | "postgresql"` detection.

### Stages A3–A4 — Testing, CI & Frontend Remediation
- [ErrorBoundary.tsx](file:///d:/CS2_StackForge/frontend/src/components/ErrorBoundary.tsx) & [main.tsx](file:///d:/CS2_StackForge/frontend/src/main.tsx): Wrapped app root in `<ErrorBoundary>`.
- [App.tsx](file:///d:/CS2_StackForge/frontend/src/App.tsx): Synchronized `?share=` and `loadAll()` initialization, added `key={activeRoom.id}` on `<MatchRoomView />`, converted brand click target to `<button type="button" className="brand link-btn">`, added `aria-current="page"` and `role="alert"`.
- [styles.css](file:///d:/CS2_StackForge/frontend/src/styles.css): Added `:focus-visible`, `#7dd3fc` anchor link contrast, `--text-muted: #8d9bb3`, `.mono` `tabular-nums`, `.link-btn`, instant `.nav-tab` switching, and `@media (max-width: 640px)` layout rules.
- [api.ts](file:///d:/CS2_StackForge/frontend/src/api.ts), [MatchRoomView.tsx](file:///d:/CS2_StackForge/frontend/src/components/MatchRoomView.tsx), [TrustWatchView.tsx](file:///d:/CS2_StackForge/frontend/src/components/TrustWatchView.tsx), [PlayerStatsView.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerStatsView.tsx), [PlayerCardTile.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerCardTile.tsx), [PlayerRegistryView.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerRegistryView.tsx), [OpsAndSettingsView.tsx](file:///d:/CS2_StackForge/frontend/src/components/OpsAndSettingsView.tsx), [CommunityImportPanel.tsx](file:///d:/CS2_StackForge/frontend/src/components/CommunityImportPanel.tsx), [PlayerAvatar.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerAvatar.tsx), [LandingAuthView.tsx](file:///d:/CS2_StackForge/frontend/src/components/LandingAuthView.tsx): Applied semantic buttons, `safeExternalUrl` link guards, explicit labels/`aria-label`s, and `role="img"` on avatar initials.

---

## 3. Final Verification Summary

| Check | Result | Scope |
| :--- | :--- | :--- |
| `pip check` | Passed (`No broken requirements found.`) | Backend `.venv` (Python 3.12.10) |
| `ruff check app tests` | Passed (`All checks passed!`) | `backend/app` and `backend/tests` |
| `bandit -r app -c pyproject.toml` | Passed (`0` issues) | `backend/app` (10,600+ LOC) |
| `pip-audit -r requirements.txt` | Passed (`No known vulnerabilities found`) | Production Python dependencies |
| `pytest -v --tb=short` | **`49 passed` (`0` failed, `0` skipped)** | Isolated temp SQLite DB + InMemory `StaticPool` |
| `npx tsc --noEmit --noUnusedLocals` | Passed (`0` errors) | Frontend TypeScript sources & unit tests |
| `npm run test` (Vitest) | **`8 passed` across 3 files** | `api.test.ts`, `LandingAuthView.test.tsx`, `ErrorBoundary.test.tsx` |
| `npm run build` | Passed | Vite production bundle (`frontend/dist`) |
| `npx playwright test` (`@axe-core/playwright`) | **`1 passed` (`0` critical/serious violations, `0` console/page errors)** | Live FastAPI + built SPA across all 7 UI views |
| Docker Non-Root Build (Stage A1) | Built `stackforge:stage-a1` (`uid=999(stackforge)`) | Verified `Dockerfile` runtime identity |
| `backend/stackforge.db` Integrity | Untouched (`Length=1806336, LastWriteTimeUtc=03-12-2026 12:53:10`) | Verified post-gate |
