# StackForge — Release Readiness Report (Phase 0 Gate)

**Repository:** `D:\CS2_StackForge`  
**Baseline Evaluated:** `main` (`d897658`) + Phase 0 Release Gate Corrections  
**Pre-Phase A Checkpoint:** `checkpoint/pre-phase-a-20261204` (`0c121f5`)  
**Decision:** **`READY FOR NEXT PHASE`**

---

## 1. Independent Review Reconciliation (`f22b2f9f-9d12-42bd-9586-ad802b483615`)

The independent adversarial reviewer (`f22b2f9f-9d12-42bd-9586-ad802b483615`) evaluated the pre-commit Phase A working tree and issued **`CHANGES REQUESTED`** with 2 BLOCKERs, 3 WARNINGs, and 3 NOTEs. Every objection was verified against `d897658` and remaining edges were closed in the Phase 0 Release Gate pass:

| Reviewer Item | Status at `d897658` | Phase 0 Verification & Action |
|---|---|---|
| **BLOCKER 1:** `async def login` blocking event loop with sync DB I/O + 260k PBKDF2 & sync scheduler lookup | **Fixed in `d897658`** | Verified [platform.py](file:///d:/CS2_StackForge/backend/app/routes/platform.py#L74-L106) offloads `login_user` via `run_in_threadpool` with `request_db_session`; [scheduler.py](file:///d:/CS2_StackForge/backend/app/services/scheduler.py#L239-L248) offloads `_find_stale_login_target` before scheduling. |
| **BLOCKER 2:** `add_feedback` & `ProposalOut.input_snapshot` leaking `PRIVATE` / `HOST_ONLY` / watchlist data to `MEMBER` | **Fixed in `d897658` + extended in Phase 0** | Verified `add_feedback` passes `viewer_is_admin=member.is_admin` ([rooms.py](file:///d:/CS2_StackForge/backend/app/routes/rooms.py#L220-L222)) and `_redact_input_snapshot` redacts proposals ([room_service.py](file:///d:/CS2_StackForge/backend/app/services/room_service.py#L105-L127)). **Phase 0 also closed a residual gap** in `_to_finalized_out` and `get_shared_lineup` (`GET /api/lineups/{share_slug}`) so finalized lineups and public share links also redact `PRIVATE` `steam_id64` and `HOST_ONLY` stats ([room_service.py](file:///d:/CS2_StackForge/backend/app/services/room_service.py#L179-L202), [room_service.py](file:///d:/CS2_StackForge/backend/app/services/room_service.py#L1094-L1125)). |
| **WARNING 1:** `TrustSignal.summary[:400]` missed in `review_watchlist_entry` | **Fixed in `d897658` + hardened in Phase 0** | Verified `[:400]` truncation in [trust_service.py](file:///d:/CS2_StackForge/backend/app/services/trust_service.py#L332); added `max_length=1000` on `WatchlistReviewRequest.review_note` ([platform.py](file:///d:/CS2_StackForge/backend/app/routes/platform.py#L434)). |
| **WARNING 2:** `get_community_standings` & `list_players?q=` `PRIVATE` leaks | **Fixed in `d897658`** | Verified redaction in [match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py#L225-L230) and [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py#L720-L756). |
| **WARNING 3:** `_resolve_steam_fields` URL scheme & frontend `safeExternalUrl` | **Fixed in `d897658`** | Verified `sanitize_safe_http_url` in [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py#L769-L771) and `safeExternalUrl` across `PlayerStatsView.tsx`, `CommunityImportPanel.tsx`, and `TrustWatchView.tsx`. |
| **NOTE 1:** Google Sheets redirect check post-hoc | **Fixed in Phase 0** | Replaced `follow_redirects=True` with manual hop validation (`follow_redirects=False`, max 5 hops) and streaming `MAX_IMPORT_BYTES` enforcement in [import_service.py](file:///d:/CS2_StackForge/backend/app/services/import_service.py#L60-L120). |
| **NOTE 2:** Clickable `<strong onClick>` elements | **Fixed in `d897658`** | Verified `0` `<strong onClick>` matches across `frontend/src/components/`. |
| **NOTE 3:** `playwright.config.ts` mode, dead `_trust_summary_for_player`, `bulk_import_players` `PlayerOut` refresh | **Fixed in `d897658` + Phase 0** | Verified `STACKFORGE_RUNTIME_MODE: 'LOCAL'` in [playwright.config.ts](file:///d:/CS2_StackForge/frontend/playwright.config.ts#L43); removed dead `_trust_summary_for_player` and refreshed `PlayerOut` after `vanity_name`/`identity_status` update in [player_service.py](file:///d:/CS2_StackForge/backend/app/services/player_service.py). |

---

## 2. Git & Database Integrity

- **Current branch:** `main` (`ahead 5` vs `origin/main` before Phase 0 commit)
- **Phase A commit:** `d89765876688a31d154fb04a5d2f87af263fdfc4` (`62` files changed)
- **Pre-Phase A checkpoint:** `checkpoint/pre-phase-a-20261204` (`0c121f585b4781a6aa4e9faaa2ffe454b60e384a`)
- **`backend/stackforge.db`:** Preserved untouched (`Length=1806336`, `LastWriteTimeUtc=2026-12-03 12:53:10`; dirty in working tree prior to Phase A and not modified during Phase 0).

---

## 3. Security & Privacy Verification

All controls verified by direct code inspection and automated regression tests (`test_security_and_modes.py`, `test_stage_a2_reliability.py`, `test_provider_contracts.py`):
- **Authentication & Sessions:** PBKDF2-HMAC-SHA256 (`260,000` iterations), SHA-256 hashed session tokens, HttpOnly session cookie + double-submit `X-CSRF-Token` cookie validation, serialized bootstrap `OWNER` assignment (`_BOOTSTRAP_LOCK` + Postgres `pg_advisory_xact_lock`).
- **RBAC Boundaries:** `MEMBER` (read-only community roster/rooms/standings + feedback/swap preview + community reports), `ADMIN`/`MODERATOR` & `OWNER`/`HOST` (mutations, trust overview, key management, role management). Verified `403` across all admin endpoints for `MEMBER` and `401` for unauthenticated calls when `STACKFORGE_RUNTIME_MODE=HOSTED_FREE` or `STACKFORGE_REQUIRE_AUTH=1`.
- **Privacy Redaction:** `PRIVATE` `steam_id64`/`avatar_url`/aliases/search (`?q=`) and `HOST_ONLY` telemetry/notes redacted for `MEMBER` across player list/profile/compare, room list/detail/feedback/proposals, finalized lineups, public share links (`/api/lineups/{share_slug}`), and community standings.
- **Stored XSS & External Input:** `sanitize_safe_http_url`, `_display_safe_url`, `safeExternalUrl`, `defusedxml.ElementTree`, streaming Google Sheets redirect/size validation.
- **Secrets & Container Hardening:** Non-Windows Fernet AEAD (`STACKFORGE_VAULT_KEY` required, fail-closed `422` when unset, `0o600` file permissions, no `b64:` fallback), trusted proxy CIDR checks for `X-Forwarded-For`/`X-Forwarded-Proto`, Docker runtime executes as `uid=999(stackforge)`.

---

## 4. Build, CI & Dialect Verification Results

| Gate | Command | Result |
|---|---|---|
| Python dependency check | `.venv\Scripts\python.exe -m pip check` | `No broken requirements found.` |
| Ruff lint | `.venv\Scripts\ruff.exe check app tests` | `All checks passed!` |
| Bandit SAST | `.venv\Scripts\bandit.exe -r app -c pyproject.toml -q` | `0` issues |
| pip-audit CVE scan | `.venv\Scripts\pip-audit.exe -r requirements.txt` | `No known vulnerabilities found` |
| Backend Pytest | `.venv\Scripts\pytest.exe -v --tb=short` | **`50 passed` (`0` failed, `0` skipped)** |
| TypeScript check | `npx tsc --noEmit --noUnusedLocals` | `0` errors |
| Vitest unit tests | `npm run test` | **`8 passed` across `3` files** |
| Vite production build | `npm run build` | Built cleanly (`dist/index.html`, JS `319.70 kB`, CSS `9.41 kB`) |
| Playwright E2E + axe-core | `npx playwright test --reporter=list` | **`1 passed`** (`0` critical/serious WCAG violations, `0` console/page errors) |
| Docker non-root build | `docker build -t stackforge:phase0-verify . && docker run --rm --entrypoint id stackforge:phase0-verify` | Built cleanly; `uid=999(stackforge) gid=999(stackforge)` |
| PostgreSQL 16 compatibility | Live `postgres:16-alpine` container (`run_migrations` idempotency + auth + demo seed + room + generate + finalize + result + standings + ops overview) | **Passed** (`engine: postgresql`, `10` standings rows, `owner: OWNER`) |
| GitHub Actions CI | [ci.yml](file:///d:/CS2_StackForge/.github/workflows/ci.yml) | Inspected & aligned with local gates (not yet triggered remotely on GitHub) |

---

## 5. Gate Decision & Conditions

- **Decision:** **`READY FOR NEXT PHASE`**
- **Rationale:** Phase A security, DB session lifecycle, query batching, and frontend accessibility controls are implemented and verified across SQLite, PostgreSQL 16, Docker non-root runtime, Vitest, and Playwright+axe. Remaining work belongs to Phases B, C, and D before production deployment.
