# StackForge — Project Arsenal Audit & Acceptance Report

> **Repository:** `D:\CS2_StackForge`  
> **Branch / Baseline Commit:** `main` @ `0c121f5` (working tree clean except runtime-refreshed `backend/stackforge.db`)  
> **Audit Mode:** Strictly Read-Only (`0` application code, schema, dependency, or plugin mutations)  
> **Rule Applied:** Global Project Arsenal (`~/.gemini/config/rules/project-arsenal.md`)  
> **Audit Date:** `2026-12-04`

---

## 1. Current Project Understanding

### 1.1 Detected Stack & Runtime Baseline

| Layer | Manifest / Entrypoint | Verified Stack & Versions |
| :--- | :--- | :--- |
| **Backend API** | `backend/pyproject.toml`, `backend/requirements.txt`, `backend/app/main.py` | Python `3.12.10` (`backend/.venv`), FastAPI `0.165.0`, Pydantic `2.14.4`, Uvicorn `0.54.0`, HTTPX `0.28.1`, OpenPyXL `3.1.5`, `python-multipart 0.0.34` |
| **Data Layer** | `backend/app/database.py`, `models.py`, `migrations.py`, `migrate_db.py` | SQLAlchemy `2.1.9`, `psycopg[binary] 3.3.9`; `23` ORM tables supporting **SQLite** (`LOCAL`) and **PostgreSQL 16 / Neon** (`HOSTED_FREE`); startup `create_all()` + `_add_column_if_missing()` |
| **Backend Tests** | `backend/requirements-dev.txt`, `backend/tests/` | `pytest 9.2.0` (`anyio 4.16.0`), `10` test files (`40` collected tests passing at `0c121f5`); no `ruff`, `mypy`, `bandit`, `pip-audit`, or `.github/workflows/` |
| **Frontend SPA** | `frontend/package.json`, `tsconfig.json`, `vite.config.ts`, `frontend/src/` | Node.js `v24.11.1`, React `18.3.1`, TypeScript `5.6.3` (`strict: true`), Vite `5.4.11`, `lucide-react 0.460.0`; custom dark tactical CSS (`src/styles.css`, `579` lines); `0` frontend unit/E2E tests |
| **Integrations** | `backend/app/providers/*`, `services/import_service.py` | Steam (`?xml=1` + optional `ISteamUser` Web API), Leetify Public CS API v3, FACEIT Data API v4 (`FACEIT_API_KEY`), CSWatch public JSON API (`25/min` cap, `CLARIFICATION_REQUIRED`), Google Sheets / `.csv` / `.xlsx` read-only import, CSStats URL parse-only |
| **Runtime Modes & Deploy** | `backend/app/config.py`, `Dockerfile`, `render.yaml`, `Start-StackForge.ps1` | **`LOCAL`**: SQLite + optional local-dev host bypass + in-process `asyncio` 24h scheduler + Windows DPAPI secrets + Vite `:5174` / Uvicorn `:8001` launcher. **`HOSTED_FREE`**: external PostgreSQL required, ephemeral SQLite blocked, mandatory PBKDF2/cookie/Bearer auth + double-submit CSRF, scheduler disabled (`disabled_in_hosted_free`), multi-stage Docker serving built SPA from `python:3.12.10-slim` |

### 1.2 Architecture & Core Domain Boundaries
- **Modular Monolith (`backend/app/`):**
  - `routes/` (`platform.py`, `players.py`, `rooms.py`) exposes `65` OpenAPI operations consumed cleanly by `60` API helpers in `frontend/src/api.ts` (`0` contract mismatches).
  - `optimizer/` (`normalizer.py`, `engine.py` `stackforge_126_v2`) runs pure, deterministic evaluation across all `126` unique unordered 5v5 partitions with hard constraints (`lock`, `together`, `opponent`), `None`-preserving missing-data handling, manual ratings excluded, and **zero** map picking (`INTERNAL_MAP_POOL` is internal only).
  - `trust_service.py` separates `OFFICIAL_ENFORCEMENT`, `THIRD_PARTY_REPUTATION`, `COMMUNITY_REPORT`, `DEMO_BEHAVIOURAL_SIGNAL`, and `HUMAN_REVIEWED_EVIDENCE`, keeping skill metrics non-accusatory and missing/stale CSWatch responses non-verdict.

---

## 2. Existing Tools Reused & Live Arsenal Verification

All arsenal capabilities installed on the workstation (`D:\Antigravity\Documentation\ARSENAL_INVENTORY.md`, Antigravity `1.5.19` / `hub-2.37.0`, Windows 11, 16 GB RAM) were tested read-only against `D:\CS2_StackForge`:

| Arsenal Tool / Capability | Test Method Executed (Read-Only) | Status | Observed Evidence & Notes |
| :--- | :--- | :---: | :--- |
| **AGY Fast (`agy-fast` v0.3.4)** | `batch_search` (`FastAPI\|APIRouter`, `useState\|useEffect`, git `status --short`) + `quick_outline` (`main.py`, `models.py`, `App.tsx`) | **PASS** | Resolved exact files (`routes/*`, `10` React components), git diff `M backend/stackforge.db`, and AST symbol ranges (`23` models, `424`-line `App.tsx`) cleanly |
| **RTK CLI (`rtk 1.3.0`)** | Ran `rtk --version`, `rtk git status`, `rtk git log -n 4 --oneline` | **PASS** | Returned compact status and commit history (`exit code 0`) |
| **Context7 (`context7` v1.0.1 MCP)** | `resolve-library-id` (`FastAPI`) + `query-docs` (`/websites/fastapi_tiangolo`, `lifespan` + SQLAlchemy deps) | **PASS** | Resolved `/websites/fastapi_tiangolo` (`4315` snippets, score `78.46`) and returned official FastAPI `lifespan` + DB session docs |
| **shadcn MCP (`shadcn@latest`)** | Connected via `call_mcp_tool` -> `get_project_registries` | **PASS** | MCP connection works cleanly; returned empty project registries because `D:\CS2_StackForge` has no `components.json` (uses custom CSS) |
| **Security Hooks (`hooks.json`)** | Live `PreToolUse` test on `run_command` + dry stdin checks on `destructive_gate.py` and `rtk_scoped_rewrite.py` | **PASS** | `secret_detector.py` blocked synthetic AWS key ID live at `PreToolUse` (`decision: deny`, logged in `D:\Antigravity\Logs\Audit\hooks_audit.jsonl`); `destructive_gate.py` stripped `rtk` prefix and returned `force_ask` (`exit 0`); `rtk_scoped_rewrite.py` rewrote `git status --short` (`exit 0`) |
| **Specialist Agents (`D:\Antigravity\Agents\`)** | Registered 8 read-only roles (`EnableWriteTools: false`) via `define_subagent` and executed parallel audit + `independent-code-reviewer` challenge | **PASS** | All 8 agents returned file:line-grounded findings with zero file contention; nuance: `.md` agents in `D:\Antigravity\Agents\` are not auto-mounted by `invoke_subagent` without `define_subagent` or explicit prompt routing |
| **Graphify (`0.9.22`)** | Verified `graphify.exe` on `PATH` and `graphify --help`; checked `D:\CS2_StackForge\graphify-out` | **PARTIAL / NOT VERIFIED** | CLI (`graphify.exe`) and `~/.gemini/config/skills/graphify/SKILL.md` work (`exit 0`), **but** `graphify-out/` does not exist in `D:\CS2_StackForge` and was not generated to avoid mutating the repo during audit |
| **Browser Debugging (`chrome-devtools-plugin` vs `browser` subagent)** | Inspected `plugins/chrome-devtools-plugin/` (`1.10.1`) and `~/.gemini/config/mcp_config.json`; reviewed `<mcp_servers>` | **FAIL (MCP) / PASS (Built-in)** | `chrome-devtools-plugin` provides 6 Markdown skills (`a11y`, `lcp`, `cookie`, `memory-leak`), **no `.mcp.json`**, and `chrome-devtools` MCP is **not mounted** in `mcp_config.json`. Built-in `browser` subagent worked on prior checks (`127.0.0.1:5174` / `18098`) but was not re-invoked in this audit-only pass |

### Existing Global Skills Already Applicable Without New Installs
- **Backend / DB:** `fastapi-pro`, `python-fastapi-development`, `sql-optimization`, `supabase-postgres-best-practices`, `security-and-hardening`, `test-driven-development`.
- **Frontend / Design / QA:** `react-typescript-architecture`, `ui-ux-pro-max`, `60fps-animation`, `accessible-animation`, `animation-principles`, `micro-interaction`, `a11y-debugging`, `modern-web-guidance`.

---

## 3. Newly Discovered Recommendations (Ranked Group A / B / C)

Evaluated strictly against Windows 11, Antigravity `1.5.19` (`hub-2.37.0`), 16 GB RAM, Render Free (`512 MB`) + Neon Free constraints, and zero duplication of existing arsenal tools.

### Group A — Recommended for This Project
1. **`defusedxml` (`requirements.txt`, Python PyPI, PSF License)**
   - **Gap closed:** `backend/app/providers/steam.py:3, 50, 100` parses unauthenticated remote `?xml=1` responses using stdlib `xml.etree.ElementTree.fromstring`.
   - **Impact:** Drops XML entity-expansion / quadratic blowup DoS risk in 2 lines with ~30 KB footprint and zero runtime overhead.
2. **Playwright + `@axe-core/playwright` + Vitest + `@testing-library/react` (Frontend `devDependencies`)**
   - **Gap closed:** `frontend/package.json` currently has **0** automated unit tests, component tests, E2E specs, or WCAG accessibility checks.
   - **Impact:** Guards pure frontend helpers (`parseSteamInput`, safety warnings, auth token/cookie cleanup in `App.tsx` / `api.ts`), key user journeys, and WCAG 2.1 AA regressions cleanly on Node `v24.11.1`.
3. **`ruff` + `bandit` + `pip-audit` (`backend/requirements-dev.txt`) + `.github/workflows/ci.yml`**
   - **Gap closed:** No Python linter, static security analyzer (SAST), dependency CVE check, or CI gate runs automatically before pushes.
   - **Impact:** Fast sub-second lint/security feedback (`ruff check`, `bandit -r app`, `pip-audit`) with zero production image bloat (dev-only).
4. **Mount `chrome-devtools-mcp@latest` in MCP Config (Reusing Installed `chrome-devtools-plugin` `1.10.1`)**
   - **Gap closed:** StackForge already has `chrome-devtools-plugin` skills installed (`a11y-debugging`, `debug-optimize-lcp`, `cookie-debugging`), but `chrome-devtools` MCP is missing from `mcp_config.json`.
   - **Impact:** Activates CSS style inspection, LCP traces, cookie inspection, and heap snapshots without adding any new plugin.
5. **Pytest Isolation Harness (`backend/tests/conftest.py` + `httpx.MockTransport`)**
   - **Gap closed:** Eliminates shared global vault/rate-limit/single-flight leakage across tests and verifies real `SteamProvider` XML, `FaceitProvider`, and `CSWatchProvider` HTTP adapters instead of bypassing them with stub classes.

### Group B — Interesting Optional Tools Worth Evaluating
1. **`motion` (`motion/react`, MIT):** ~18–25 KB gzipped; only justified if the user wants animated `layoutId` player movement when swapping/re-rolling 5v5 teams in `MatchRoomView` (must wrap with `<MotionConfig reducedMotion="user">`).
2. **Scoped `graphify` Graph Build (`.agents/` / gitignored `graphify-out/`):** Useful before a major refactor of `player_service.py` (`2,137` lines) or `room_service.py` (`967` lines) using the already-installed `graphify 0.9.22` CLI.
3. **`Alembic` (`requirements.txt`):** Defer until the first non-additive schema change (e.g., changing `FinalizedLineup`/`MatchResult.generation_id` `ON DELETE CASCADE` to `RESTRICT`, or adding constraints/indexes on existing Postgres tables).
4. **`Awpy` (`MIT`):** Already evaluated in `docs/INTEGRATIONS.md` as the preferred deferred `P3` `.dem` demo parser (isolated in `ProcessPoolExecutor(max_workers=1)`, `<= 250 MB` limit).

### Group C — Unnecessary, Duplicate, Incompatible, or Unsafe (Excluded)
1. **Tailwind CSS + full `shadcn/ui` migration (`components.json`):** Rejected as overengineering. `frontend/src/styles.css` (`579` lines) is already dark-mode cohesive, crisp, and fast; fixing `:focus-visible`, ARIA, contrast, and mobile grid rules in `styles.css` achieves WCAG AA with minimal churn.
2. **Redis / Celery / Microservices:** Rejected. Incompatible with Render Free single-container deployment and Windows one-click launch; duplicates `refresh_coordinator.py` and stdlib `asyncio` scheduler.
3. **Full `asyncpg` + `aiosqlite` SQLAlchemy rewrite:** Rejected. Rewriting 3,000+ lines of working sync service logic + tests is excessive churn when short-lived `SessionLocal()` scopes around `await` HTTP calls + batched queries solve connection pinning cleanly.
4. **Marketplace plugins (`sonarqube`, `orca-security`, `harness-antigravity`, `fastapi-mcp`):** Rejected. Enterprise SaaS/pipeline tools and MCP route exposure add unnecessary complexity and attack surface for a 10–30 player community tool.
5. **`gsap-web` / `threejs-animation`:** Rejected. MatchRoom is a data-dense tactical workbench, not a scroll-marketing site or 3D showcase.

---

## 4. Relevant Plugin Updates

| Installed Plugin (`agy plugin list --json`) | Installed Version | Relevance to StackForge | Update Check Status |
| :--- | :---: | :--- | :--- |
| `agy-fast` | `0.3.4` | High (`batch_search`, `quick_outline`, `apply_edits`) | **NOT VERIFIED** — `agy 1.5.19` CLI (`list/install/enable/disable/validate`) exposes no `outdated` subcommand; keep pinned (working cleanly) |
| `context7` | `1.0.1` | High (FastAPI / Pydantic / SQLAlchemy / React 18 docs) | **NOT VERIFIED** (no upstream version endpoint exposed via CLI/Marketplace) |
| `chrome-devtools-plugin` | `1.10.1` | High (once `chrome-devtools-mcp` added to `mcp_config.json`) | **NOT VERIFIED** |
| `modern-web-guidance-plugin` | `1.0.2` | Medium–High (React DOM/a11y/security guidance) | **NOT VERIFIED** |
| `superpowers` | `7.0.2-agy.a9b6a98c` | Medium (TDD / review / worktree workflows) | **NOT VERIFIED** |
| `supabase` | `0.1.17-agy.a224d9f1` | Low–Medium (PostgreSQL indexing/query best-practice skill useful for Neon) | **NOT VERIFIED** |
| `figma` | `2.2.174-agy.82ddeba0` | Low (no `.figma.ts` or Figma workflow in repo) | **NOT VERIFIED** |
| `android-cli-plugin`, `browse`, `gemini-api`, `google-antigravity-sdk`, `google-developer-knowledge` | Active globally | Outside StackForge core web/FastAPI stack (leave untouched globally) | **NOT VERIFIED** |

---

## 5. Creative Frontend Opportunities (Validated Against Code)

Audited across `frontend/index.html`, `src/styles.css`, `src/App.tsx`, `MatchRoomView.tsx`, `DashboardView.tsx`, `PlayerCardTile.tsx`, `PlayerAvatar.tsx`, and `LandingAuthView.tsx`:

1. **Accessibility & Keyboard Craft (Highest Priority UI Fix):**
   - **Focus visibility (`styles.css:251-254`):** `.input:focus` strips `outline: none` without a focus shadow, and `.btn` / `.nav-tab` have **no** `:focus-visible` indicator. Add high-contrast amber `2px` `:focus-visible` outlines globally.
   - **Semantic controls (`App.tsx:159`, `DashboardView.tsx:190`, `MatchRoomView.tsx:635`, `PlayerCardTile.tsx:71`, `TrustWatchView.tsx:190`):** Replace clickable `<div>`/`<strong>` elements with native `<button type="button">` and add `aria-label` on icon-only buttons (`Lock`, `RefreshCw`, `UserMinus`, `×`, `EyeOff`, feedback approve/reject), `htmlFor`/`id` on form labels (`LandingAuthView.tsx:121-154`, `MatchRoomView.tsx:1172-1204`), `aria-current="page"` on active nav tabs (`App.tsx:174-242`), and `role="alert"` / `aria-live="polite"` on banners/toasts.
   - **WCAG AA Contrast & `tabular-nums` (`styles.css:11, 58-60`):** Lighten `--text-muted` from `#6c7a93` (~3.5:1–4.0:1 on dark panels) to `>= #8896ae` (`>= 4.5:1`), raise micro-badges (`0.67rem`–`0.72rem`) to `>= 0.75rem`, and add `font-variant-numeric: tabular-nums` to `.mono` so ratings/diffs/KDs align crisply.
2. **Responsive Breakpoints (`styles.css:318-325, 518-525`):**
   - Add a `<= 640px` mobile breakpoint: collapse `.cs2-stat-strip` from 4 cramped columns to `2x2`, replace inline fixed widths (`240px`, `190px`, `260px`, `230px`, `180px` in `App.tsx`, `DashboardView.tsx`, `MatchRoomView.tsx`) with fluid `min(100%, ...)`, enlarge coarse-pointer hit targets on `.btn-xs`, and prevent the sticky topbar from consuming vertical viewport height on mobile.
3. **Tactical CS2 Polish (Zero/Low Bloat):**
   - Add a slim CSS **Team A vs Team B Strength Balance Bar** between team headers in `MatchRoomView` showing split symmetry at a glance.
   - Replace plain `"SF"` text inside `.brand-mark` (`App.tsx:166`) with a crisp geometric SVG crosshair/anvil icon (`aria-hidden="true"`), add CSS rotation while refreshing instead of `"..."`, smooth CSS `grid-template-rows` disclosures, and remove dead `.hero-balance-pill` CSS (`styles.css:564-571`).
   - *(Optional Group B)* `motion/react` `layoutId` spring transitions when players swap teams (`MotionConfig reducedMotion="user"`).

---

## 6. Agent Orchestration Assessment

- **What Worked:** Defining scoped read-only specialists (`chief-architect`, `creative-director`, `frontend-engineer`, `backend-engineer`, `database-architect`, `security-auditor`, `qa-engineer`) with `EnableWriteTools: false` and challenging their claims with an `independent-code-reviewer` caught real high-severity bugs (`POST /api/auth/login` sync event-loop crash, Trust Watch `source_url` stored XSS, moderator watchlist RBAC leak, `retry_eligible` override, `ops_service` `"engine": "sqlite"` hardcode + missing rollback, and `list_rooms` `8N+1` queries) while cleanly filtering out Tailwind/Redis/async-ORM/SaaS-plugin overengineering.
- **Tooling Friction Observed:**
  1. Static role files in `D:\Antigravity\Agents\*\agent.md` are **not** automatically registered in `invoke_subagent`'s type list; sessions must register them via `define_subagent` (or pass role instructions to `research`) before delegating.
  2. File ownership isolation worked cleanly because all 8 audit subagents had `EnableWriteTools: false`; for future implementation phases, `/swarm` with `workspace: "share"` or git worktrees must keep strict disjoint file assignments.

---

## 7. Engineering Risks (Challenged & Source-Verified)

### Critical
1. **`POST /api/auth/login` Crashes (`RuntimeError: no running event loop`) in `LOCAL` Mode with Stale Linked Players (`backend/app/routes/platform.py:72-82`, `backend/app/services/scheduler.py:34-41, 204-219`)** — **`CONFIRMED`**  
   - `login()` is a synchronous `def` route (runs in AnyIO worker thread, no running asyncio loop) yet calls `scheduler.schedule_stale_refresh_for_login(user.linked_steam_id64)` -> `asyncio.create_task(...)` directly when `_scheduler_disabled()` is `False` (`LOCAL` outside `pytest`). Fix: make `login` `async def` (offloading PBKDF2 verify to `asyncio.to_thread`) or schedule safely on a captured/running loop via `BackgroundTasks`.

### High
2. **Stored XSS via Unvalidated `source_url` & Unconstrained `category` in Trust Watch (`backend/app/routes/platform.py:384-400, 447-456`, `trust_service.py:183-192`, `frontend/src/components/TrustWatchView.tsx:210, 280`)** — **`CONFIRMED`**  
   - Any `MEMBER` can submit `source_url: "javascript:..."` or forge `category` via `POST /api/trust/reports`; rendered verbatim into `<a href={...}>` clicked by `OWNER`/`ADMIN`, and raw session tokens sit in `localStorage` (`frontend/src/api.ts:24-31`).
3. **Private Moderator Watchlist & Player Visibility Settings Bypassed on Read Endpoints (`backend/app/routes/players.py:24-42, 97-105`, `services/player_service.py:379-386, 659-706, 1037-1049`)** — **`CONFIRMED`**  
   - `MEMBER` callers receive private `watchlist_status`/`watchlist_reason` in `PlayerOut.trust_summary` and full stats/notes even when `stats_visibility="HOST_ONLY"` or `profile_visibility="PRIVATE"`.
4. **Synchronous `Session` Pinned Across Multi-Second `async def` HTTP Refreshes + `list_rooms` `8N+1` & Unbounded Snapshot Scans (`routes/{players,rooms,platform}.py`, `player_service.py:557-712, 1139-1765`, `room_service.py:132-199, 347-358`)** — **`CONFIRMED`**  
   - `QueuePool` Postgres slots stay checked out during slow provider HTTP awaits and `asyncio` loop stalls on WAN queries; `list_rooms` emits `1+8N` queries, `_build_player_inputs` triggers `10` N+1 stat queries per generation, `to_players_out_batch` transfers full historical `payload_json` blobs, and batch refresh routes hit Steam 1-by-1 instead of 100-ID batches.
5. **`ProviderSnapshot.retry_eligible` Forced to `False` + Production CSWatch Test Hack (`backend/app/services/player_service.py:85, 1161-1163, 1333, 1370, 1419, 1493, 1672`)** — **`CONFIRMED`**  
   - Transient failures from Steam, FACEIT, CSWatch, and Leetify exceptions persist `retry_eligible=False`; L1161-1163 silently disables CSWatch whenever an injected `steam_provider` is configured.
6. **Cleartext-Equivalent `b64:` Credential Vault on Linux/Docker + Container Running as `root` (`backend/app/services/secrets_service.py:35-56`, `Dockerfile:10-29`)** — **`CONFIRMED`**  
   - Non-Windows disk writes use Base64 with default permissions (`0644`), and the runtime Docker container runs as UID `0`.
7. **Rate-Limit Bypass (`X-Forwarded-For` Spoofing), Email Lockout DoS & Unbounded In-Memory Buckets (`backend/app/services/auth_service.py:27-28, 78-108`)** — **`CONFIRMED`**  
   - Rate limiters trust arbitrary `X-Forwarded-For` headers, lock out known emails across all IPs, never evict old keys, and reset across restarts/multiple workers.

### Medium
8. **`ops_service.py` Missing `db.rollback()` & Hardcoded `"engine": "sqlite"` (`backend/app/services/ops_service.py:29-33, 170`)** — **`CONFIRMED`**  
   - A failed Postgres health probe leaves subsequent queries on `db` in `InFailedSqlTransaction`; `/api/ops/overview` reports `"sqlite"` even on PostgreSQL 16.
9. **Database Integrity & Parity Hardening (`models.py:130, 215, 376, 487, 503`, `player_service.py:1351`, `trust_service.py:94,122,189,275`, `migrate_db.py:42-44`)** — **`CONFIRMED`**  
   - `FinalizedLineup.generation_id` and `MatchResult.generation_id` use `ondelete="CASCADE"` instead of `RESTRICT`; `TeamGeneration` lacks `UniqueConstraint("room_id", "proposal_number")`; `MatchRoom.version` is never checked for optimistic locking; `TrustSignal.summary[:400]` / `Player.refresh_error[:255]` omit truncation for Postgres strict `VARCHAR`; missing composite `(player_id, fetched_at/captured_at DESC)` and FK indexes; `migrate_db.py` loads full tables unchunked.
10. **Google Sheets / XML / Upload Guardrails (`import_service.py:30-55`, `steam.py:3, 50, 100`, `platform.py:281, 305`)** — **`CONFIRMED`** *(arbitrary-host SSRF downgraded to low `PARTIALLY_VALID` since `import_service.py:47` pins `https://docs.google.com/...`, though `netloc`, `gid.isdigit()`, redirect hops, upload size caps, and `defusedxml` hardening are still missing)*.
11. **Frontend Lifecycle & QA Gaps (`App.tsx:44-87`, `MatchRoomView.tsx:106-111`, `frontend/package.json`)** — **`CONFIRMED`**  
    - `MatchRoomView` leaks post-match result/filter inputs across room switches (`key={activeRoom.id}` missing), `App.tsx` concurrent `useEffect` calls race on `setLoading(false)`, no React `ErrorBoundary`, missing `busy` guards on resolve/remove buttons, and zero frontend unit/E2E tests or CI workflow.

### Low / Documentation Drift
12. `docs/ARCHITECTURE.md:3, 10` refers to DB solely as SQLite; `docs/DEVELOPMENT.md:80-88` omits `test_production_readiness_and_perf.py` and `test_security_and_modes.py`; `styles.css:564-571` contains unused `.hero-balance-pill`; `Single-Flight` keyed on `(id, scope)` rather than `(id, provider)` overlaps `all` vs single-provider calls; client-supplied audit actors (`finalized_by`, `reviewed_by`).

---

## 8. Prioritized Improvement Roadmap

| Phase | Priority Items | Rationale |
| :--- | :--- | :--- |
| **Phase A — Critical Bug & Security Patch** | 1. Fix `login` async/worker-thread event loop crash (`platform.py:72`, `scheduler.py:219`)<br>2. Validate `http/https` URLs (`source_url`, `steam_profile_url`, etc.), restrict `TrustReportRequest.category`, drop raw JSON token exposure for browser clients<br>3. Redact private `watchlist_*` & enforce `stats_visibility` / `profile_visibility` for `MEMBER`<br>4. Add `defusedxml` (`steam.py`), block Linux `b64:` key persistence or require env vars, non-root `USER` in `Dockerfile`, `db.rollback()` + dynamic engine name in `ops_service.py`<br>5. Harden `X-Forwarded-For` trust boundary, `docs.google.com` + `gid.isdigit()` + upload byte cap | Eliminates live crash path (`LOCAL` login), stored XSS + token hijack, RBAC privacy leak, Postgres aborted-transaction risk, and container root/secret exposure |
| **Phase B — Connection Pool, Query & Refresh Optimization** | 1. Release DB `Session` before `await httpx` provider calls in refresh/import/trust routes; reuse a shared `httpx.AsyncClient` in `lifespan`<br>2. Batch `list_rooms` (`1+8N` -> `<=4` queries) and `_build_player_inputs` (`prefetched_stat_rows`), fetch only latest snapshot rows/defer `payload_json` in `to_players_out_batch`, batch Steam 100-ID fetches<br>3. Fix `retry_eligible=None` in `player_service.py` and remove CSWatch test-only bypass at L1161-1163; truncate `TrustSignal.summary[:400]` / `Player.refresh_error[:255]`; switch `FinalizedLineup`/`MatchResult` `generation_id` FK to `RESTRICT` + add `(room_id, proposal_number)` uniqueness | Prevents Neon Free pool exhaustion/WAN lag, restores accurate retry telemetry, and protects historical match records |
| **Phase C — Frontend Polish, WCAG AA & Automated QA** | 1. Add `:focus-visible`, convert clickable `div`/`strong` to `<button>`, add `aria-label`/`htmlFor`/`aria-current="page"`/`role="alert"`, bump `--text-muted` contrast, add `tabular-nums` & `@media (max-width: 640px)`<br>2. Pass `key={activeRoom.id}` on `MatchRoomView`, add React `ErrorBoundary`, fix `App.tsx` concurrent loading race, lazy-split admin views<br>3. Add `backend/tests/conftest.py` + `httpx.MockTransport` provider tests + `migrate_db.py` test + `Vitest` + `Playwright` smoke + `@axe-core/playwright` + `.github/workflows/ci.yml`<br>4. Sync `docs/ARCHITECTURE.md` and `docs/DEVELOPMENT.md` | Brings UI to WCAG 2.1 AA + mobile usability, stops cross-room form leaks, and builds continuous regression protection |

---

## 9. Estimated Complexity

| Phase | Estimated Scope | Complexity & Risk |
| :--- | :--- | :--- |
| **Phase A** | ~8–10 backend files + `TrustWatchView.tsx` + `Dockerfile` + `requirements.txt` (`defusedxml`) + tests | **Medium** (surgical fixes, low architectural risk; high security/reliability return) |
| **Phase B** | `player_service.py`, `room_service.py`, `models.py`/`migrations.py`, `providers/steam.py`, `main.py` | **Medium–High** (careful SQLite/Postgres testing required when refactoring `refresh_player_profile` session scoping & FK/index migrations) |
| **Phase C** | `styles.css`, `App.tsx`, `MatchRoomView.tsx`, `LandingAuthView.tsx`, new `vitest`/`playwright`/`.github/workflows/ci.yml` + 2 docs | **Medium** (additive UI/test work; decompose `MatchRoomView` incrementally without behavior changes) |

---

## 10. What Should NOT Be Changed

1. **Preserve Core Matchmaking & Trust Invariants:** Do **not** add map picking/vetoes, include `manual_rating` in balancing, convert missing metrics (`None`) to `0`, output uncalibrated win probabilities, or merge CSWatch reputation into official Valve verdicts or skill ratings (`engine.py`, `normalizer.py`, `cswatch.py`).
2. **Keep the Modular Monolith & Custom CSS:** Do **not** introduce Redis, Celery, microservices, full `asyncpg`/`aiosqlite` rewrite, or rewrite `styles.css` into Tailwind + `shadcn/ui`.
3. **Preserve `HOSTED_FREE` Safety Gates & One-Click Windows Launcher:** Do **not** weaken ephemeral SQLite blocking, mandatory auth/CSRF in hosted mode, disabled background scheduler in `HOSTED_FREE`, or zero-config Windows `Start-StackForge.bat` / DPAPI local vault UX.
4. **Preserve Additive Schema Compatibility & Strictly Maintained Docs:** Do **not** drop legacy schema columns (like `manual_rating`), and do **not** bloat documentation with speculative ADRs or enterprise SaaS plugins (`sonarqube`, `orca-security`, `harness`, `fastapi-mcp`).
