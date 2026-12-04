# StackForge — Testing & CI Modernization Report (Phase A)

**Repository:** `D:\CS2_StackForge`  
**Workflow:** [.github/workflows/ci.yml](file:///d:/CS2_StackForge/.github/workflows/ci.yml)

## 1. Automated Tooling & Test Architecture Added

### Backend Quality, Security & Contract Suites
- **Pinned Dev Tooling ([backend/requirements-dev.txt](file:///d:/CS2_StackForge/backend/requirements-dev.txt), [backend/pyproject.toml](file:///d:/CS2_StackForge/backend/pyproject.toml)):**
  - `ruff==0.17.6` (`select = ["E", "F", "B", "S"]`)
  - `bandit==1.9.4` (scanning `app/`)
  - `pip-audit==2.10.1` (scanning `requirements.txt`)
  - `pytest>=8.3.0`
- **Global Test Isolation ([backend/tests/conftest.py](file:///d:/CS2_StackForge/backend/tests/conftest.py)):**
  - `autouse` fixture resetting `auth_service._LOGIN_ATTEMPTS`, `_ENDPOINT_RATE_BUCKETS`, `refresh_coordinator._last_call_at` / `_provider_windows` / `_in_flight`, and `CSWatchProvider._request_timestamps` between every test.
- **Provider HTTP Contract Suite ([backend/tests/test_provider_contracts.py](file:///d:/CS2_StackForge/backend/tests/test_provider_contracts.py)):**
  - Uses injected `httpx.MockTransport` (zero live network) to test `SteamProvider` (Web API vanity, summaries, bans + keyless XML fallback + fail-closed keyless bans), `FaceitProvider` (nickname & SteamID64 profile + CS2 stats + 404/429 handling), `CSWatchProvider` (`NOT_FOUND`, `RATE_LIMITED`, `UNKNOWN`, `FLAGGED`, `STALE` preservation, 25/min sliding window cap), and `LeetifyProvider` (429 `Retry-After` backoff, `retry_eligible=True`, `PRIVATE`, `NOT_LINKED`).
- **Stage A2 Reliability Suite ([backend/tests/test_stage_a2_reliability.py](file:///d:/CS2_StackForge/backend/tests/test_stage_a2_reliability.py)):**
  - Verifies async routes have **0 active DB sessions** open while awaiting external provider calls, `retry_eligible=True` persistence, column truncation bounds (`<= 400`), batched `list_rooms` / `_build_player_inputs` SQL query counts (`<= 20 SELECTs` across 3 rooms x 10 players), `ops_service` `db.rollback()` error recovery + engine detection, and Google Sheets URL validation.

### Frontend Unit, E2E & WCAG Accessibility Suites
- **Unit Tests ([frontend/vitest.config.ts](file:///d:/CS2_StackForge/frontend/vitest.config.ts), [frontend/src/__tests__/](file:///d:/CS2_StackForge/frontend/src/__tests__/api.test.ts)):**
  - `api.test.ts` (5 tests): `parseSteamInput`, `X-CSRF-Token` injection on mutations only, `Bearer` token header propagation, and structured `ApiError` (`status`, `code`, `reasons`).
  - `LandingAuthView.test.tsx` (2 tests): bootstrap signup gating, login mode toggle, and local-dev bypass entry.
  - `ErrorBoundary.test.tsx` (1 test): accessible `role="alert"` fallback and recovery action.
- **E2E & Accessibility Smoke Suite ([frontend/playwright.config.ts](file:///d:/CS2_StackForge/frontend/playwright.config.ts), [frontend/tests/e2e/smoke.spec.ts](file:///d:/CS2_StackForge/frontend/tests/e2e/smoke.spec.ts)):**
  - Launches headless Chromium against FastAPI serving `frontend/dist` with an isolated temporary SQLite DB (`STACKFORGE_RUNTIME_MODE=LOCAL`, `STACKFORGE_DISABLE_SCHEDULER=1`), seeds 10 demo players, navigates all 7 tabs (`Match Room`, `Players`, `Dashboard`, `Player Stats`, `Player Cards`, `Trust Watch`, `Ops & Keys`), asserts zero console/page errors, and runs `@axe-core/playwright` (`0` `critical` or `serious` WCAG violations allowed).

---

## 2. CI Pipeline Gates (`.github/workflows/ci.yml`)

1. **`backend` job (`ubuntu-latest`, Python `3.12.10`):**
   - `pip install -r requirements-dev.txt && pip check`
   - `ruff check app tests`
   - `bandit -r app -c pyproject.toml`
   - `pip-audit -r requirements.txt`
   - `pytest -v --tb=short` (ephemeral SQLite `/tmp/stackforge_ci.sqlite`, dynamic Fernet `STACKFORGE_VAULT_KEY`)
2. **`frontend-and-e2e` job (`ubuntu-latest`, Node `24.11.1`, depends on `backend`):**
   - `npm ci`
   - `npx tsc --noEmit --noUnusedLocals`
   - `npm run test` (Vitest)
   - `npm run build` (`tsc -b && vite build`)
   - Installs backend runtime + Chromium (`npx playwright install chromium --with-deps`) and executes `npx playwright test`

---

## 3. Executed Verification Results (Final Post-Edit State)

- `pip check` -> `No broken requirements found.`
- `ruff check app tests` -> `All checks passed!`
- `bandit -r app -c pyproject.toml -q` -> `0` findings
- `pip-audit -r requirements.txt` -> `No known vulnerabilities found`
- `pytest -v --tb=short` -> **`49 passed` (`0` failed, `0` skipped) in 13.52s**
- `npx tsc --noEmit --noUnusedLocals` -> `0` errors
- `npm run test` -> **`3 test files passed (8 tests)` in 3.20s**
- `npm run build` -> Built cleanly (`dist/index.html`, CSS `9.41 kB`, JS `319.70 kB`)
- `npx playwright test --reporter=list` -> **`1 passed` (`0` critical/serious axe violations across all 7 UI views, `0` console/page errors)**
