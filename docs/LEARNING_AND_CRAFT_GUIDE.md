# StackForge — Technologies, Engineering Techniques & CS2 Domain Knowledge Guide

> A complete reference of **what was used**, **how it works under the hood**, **what CS2 domain knowledge was required**, and **what engineering lessons to take away** from building StackForge (`D:\CS2_StackForge`).

---

## 1. System Architecture & Tech Stack Used

StackForge was deliberately built as a **modular monolith** rather than microservices—one FastAPI backend serving both `/api/*` and the compiled React SPA in production, backed by SQLite locally and PostgreSQL in hosted mode.

| Layer | Technologies & Exact Roles | Why Chosen |
|---|---|---|
| **Backend API** | **Python 3.12**, **FastAPI** (`0.165.0`), **Uvicorn** (`0.54.0`), **Pydantic** (`2.14.4`) | Async request handling, strong schema validation, automatic OpenAPI docs, and clean dependency injection (`Depends(get_db)`). |
| **Database & ORM** | **SQLAlchemy** (`2.1.9`), **SQLite** (local), **PostgreSQL / psycopg v3** (`3.3.9`, hosted/Neon) | Dialect-neutral ORM models plus idempotent additive DDL in `app/migrations.py`, avoiding heavy external migration infra for single-container deploys. |
| **Skill Rating Engine** | **OpenSkill** (`6.2.0`, `PlackettLuce`) | Bayesian team rating (TrueSkill-style) supporting 5v5 teams and margin-of-victory round scores. |
| **Demo Parser** | **awpy** (`3.4.0`, Rust + Polars core) | Parses Valve Source 2 CS2 `.dem` replays into ADR, KAST, opening duels, 5.25s trades, utility, and clutches without reading chat. |
| **External Data & Parsing** | **httpx** (`0.28.1`), **defusedxml** (`0.7.1`), **openpyxl** (`3.1.5`) | Async HTTP client with `TestClient` mock transports, XXE-safe XML parsing for Steam feeds, and `.xlsx` roster imports. |
| **Security & Crypto** | **cryptography** (`51.0.0`, Fernet AEAD), **hashlib** (PBKDF2-HMAC-SHA256), Windows **DPAPI** | Zero-plaintext API key vault (DPAPI on Windows, Fernet on Linux/Docker), encrypted backups, and `260,000`-iteration password hashing. |
| **Frontend** | **React 18**, **TypeScript 5.6**, **Vite 5.4**, **lucide-react** | Strict typed UI contracts (`src/types.ts`, `src/api.ts`), fast HMR dev proxy, and clean single-bundle static output. |
| **Quality & Security Gates** | **pytest** (`90` tests), **Vitest** (`8` tests), **Playwright + axe-core**, **Ruff**, **Bandit**, **pip-audit**, **GitHub Actions** | Automated regression, static security scanning, dependency CVE scanning, and WCAG accessibility verification on every push/PR. |
| **Deployment** | **Docker** (multi-stage `node:24-slim` + `python:3.12.10-slim`, non-root `uid=999`), **Render** (`render.yaml`), **Neon** | Single-container deployable with persistent `/app/data` volume or external managed Postgres. |

---

## 2. Core Computer Science, Math & Engineering Techniques

### 2.1 Combinatorial Optimization (`backend/app/optimizer/engine.py`)
- **Exact Exhaustive Search over Heuristics:** With 10 players in a 5v5 lobby, there are $\binom{10}{5} / 2 = 126$ unique unordered team splits. Instead of greedy swaps or simulated annealing, `enumerate_126_partitions` fixes `player_ids[0]` in Team A and iterates `itertools.combinations(rest, 4)` to evaluate **every single valid split** in milliseconds.
- **Canonical Partition Keys & Determinism:** `make_partition_key` sorts both teams and orders the pair `(s1, s2)` so `(A, B)` and `(B, A)` hash identically. Tie-breaking uses `SHA-256(f"{seed}:{pkey}")`, making results 100% reproducible given a room seed while supporting "regenerate" diversity.
- **Hard Constraint Filtering + Multi-Objective Scoring:** Splits violating `locked_a`, `locked_b`, `together_pairs`, or `opponent_pairs` are pruned cleanly (`UnsatisfiableConstraintsError`). Valid splits minimize a weighted objective combining:
  - Composite strength gap (`2.4×`), unknown-player balance (`3.5×`), confidence gap (`1.4×`), top-2 carry gap (`0.45×`)
  - Coverage-weighted dimension gaps (aim, utility, positioning, entry, trade, clutch, consistency) so missing stats shrink smoothly toward zero weight rather than distorting the split
  - Role imbalance (`0.55×`), recent form (`0.35×`), map-pool robustness (`0.22 × expected_gap + 0.14 × worst_gap`), and OpenSkill win-probability penalty (`|P(A wins) - 0.5| × 24 × rating_coverage`).

### 2.2 Cross-Source Calibration & Missing-vs-Zero Hygiene (`normalizer.py`, `metric_registry.py`)
- **Piecewise-Linear & Inverse-Linear Calibration:** Premier CSR (`1000–35000`), FACEIT ELO (`300–3300`), and Leetify Rating (`-0.10` to `+0.16`) live on incompatible numerical scales. `_piecewise_linear` maps each scale onto a common `[0, 100]` anchor curve; `_inverse_linear` handles "lower is better" mechanics like pre-aim degrees and reaction time (`ms`).
- **Missing ≠ Zero:** Throughout ingestion and normalization, unavailable metrics stay `NULL`/`None` rather than `0`, preventing private profiles or unlinked providers from dragging down a player's average. Out-of-bounds upstream values sanitize to `None` in `metric_registry.py`.

### 2.3 Bayesian Skill Ratings & Honest Out-of-Sample Backtesting (`outcome_rating.py`)
- **Plackett-Luce with Margin of Victory:** Configured via `PlackettLuce(mu=25.0, sigma=25.0/3.0, margin=3.0)`. A 13–2 stomp updates player `mu` and `sigma` more than a 13–11 overtime thriller.
- **Cold-Start Prior Seeding:** New players start at `mu0 = 25 + (normalized_strength - 50) * 0.25` with full initial uncertainty (`sigma0 = 25/3`), letting community outcomes take over within a few matches.
- **Event-Sourced / Replayable Design:** Rather than storing a mutable rating column that drifts out of sync when matches are voided or edited, ratings are replayed chronologically from `match_results` on demand.
- **Rolling-Origin Backtest:** To verify the rating model isn't fooling itself, `score_predictions` predicts match $t$ using *only* matches $1 \dots t-1$ and evaluates **Brier score** and **log loss** against coin-flip baselines (`0.25` and `ln(2) ≈ 0.693`), plus calibration buckets.

### 2.4 Statistical Sample Gating & Correlation-Weighted Diagnosis (`growth_service.py`, `intelligence_service.py`)
- **Sample Gating:** Player findings require `MIN_ROUNDS = 40` (~2 full matches) plus per-metric event minimums (`10` deaths for untraded %, `8` opening duels, `5` clutches) so one unlucky match never gets labeled a weakness.
- **Impact-Weighted Prioritization:** Weaknesses are ranked by `(gap below community median) × (correlation with winning)`: ADR and untraded deaths (`1.0`) and opening duels (`0.9`) rank above utility damage (`0.35`) and flash assists (`0.30`).
- **Bayesian Shrinkage for Map Stats:** Per-map performance shrinks toward the player's baseline when sample count is small (`< 3` maps gated).

### 2.5 Process Isolation, Streaming & Decompression Bomb Guards (`demo_ingest_service.py`, `import_service.py`)
- **Worker Isolation:** `.dem` parsing runs in `ProcessPoolExecutor(max_workers=1)` with bounded timeouts (`STACKFORGE_DEMO_PARSE_TIMEOUT`, default `180s`), keeping heavy Rust/Polars parsing from crashing or blocking the FastAPI web process.
- **Binary & Archive Hardening:** Verifies the Source 2 magic header (`PBDEMS2`), enforces upload byte caps while streaming (`_stream_to_disk`), validates `.zip`/`.bz2` archives against path traversal and decompression bombs, and handles Windows file-handle locking cleanly when creating temp files.
- **SSRF Redirect Hop Guard:** Google Sheets imports disable automatic redirects (`follow_redirects=False`), validate every hop (max 5) against safe `http/https` schemes/hosts, and stream-cap download bytes.

### 2.6 Security, Concurrency & Compliance Engineering
- **Non-Blocking Auth (`auth_service.py`):** Offloads `260,000`-iteration PBKDF2-HMAC-SHA256 + sync DB login checks via FastAPI `run_in_threadpool` so logins never stall the `asyncio` event loop.
- **Session & CSRF Defense:** HttpOnly session cookies store SHA-256 token hashes server-side, paired with double-submit `X-CSRF-Token` headers. `LOCAL` no-login convenience is strictly restricted to loopback (`127.0.0.1` / `::1`) clients.
- **Community-Scoped RBAC & Redaction:** Permissions resolve via `CommunityMembership.role` for the active `X-Community-Id` header. `PRIVATE` (`steam_id64`, aliases, avatars) and `HOST_ONLY` stats are redacted across rosters, proposals, finalized lineups, share links, standings, and intelligence responses.
- **Single-Flight Coalescing & Rate Limiting:** `refresh_coordinator.py` prevents duplicate concurrent API calls per `(player, provider)` and enforces provider TTLs + CSWatch's `25 req/min` sliding cap; `auth_service.py` applies thread-safe (`threading.Lock`) in-memory rate limits on sensitive endpoints.
- **Compliance by Design (`leetify_retention.py`):** Enforces Leetify's 8-hour cache limit via automated hourly/startup sweeps deleting stale snapshots/records and scrubbing stored generation snapshots, plus a global `STACKFORGE_LEETIFY_IN_BALANCER=0` opt-out.

---

## 3. CS2 Domain Knowledge Required

Building StackForge required translating Counter-Strike 2 mechanics and ecosystem realities into math and product rules:

1. **Identity & Multi-Platform Fragmentation:** CS2 players exist across Steam (`SteamID64` 17-digit `7656119...`, vanity URLs, mutable personas), Valve Premier (seasonal CSR `1,000–35,000+`), FACEIT (Levels `1–10` and Elo), and Leetify. `SteamID64` is the only stable primary key; nicknames are append-only aliases.
2. **Core CS2 Performance Metrics:**
   - **ADR (Average Damage per Round):** Baseline combat impact (~70–85 is average, 90+ is strong).
   - **KAST (%):** Rounds with a Kill, Assist, Survival, or Traded death — measures consistent round contribution beyond raw frags.
   - **Trades (5.25s window):** A death is "traded" if a teammate kills the killer within ~5.25 seconds. High *untraded death %* signals poor spacing or solo dry-peeking.
   - **Opening Duels:** First kill/death of the round — heavily swings round win probability (~65–70% round win rate on 5v4 advantage).
   - **Mechanics:** Crosshair pre-aim placement (degrees from enemy head at sight), time-to-damage / reaction time (`ms`), counter-strafing good-shots ratio (firing only when velocity drops below ~34% of max weapon speed), utility damage per round, and flash assists.
3. **CS2 Map Pool & No-Veto Design:** Active Duty pool rotation (`ancient`, `anubis`, `cache`, `dust2`, `inferno`, `mirage`, `nuke` — updated with Cache in Season 5 and configurable via `STACKFORGE_MAP_POOL`). StackForge enforces random maps so teams are balanced across the whole pool rather than letting stacks abuse map vetoes.
4. **Demo Format & Server Integration:** CS2 switched from CS:GO (`HL2DEMO`) to Source 2 (`PBDEMS2` header). Automated community servers use the **MatchZy** plugin, which emits `POST` demo uploads at match end.
5. **Fairness & Anti-Cheat Ethics:**
   - Steam `NumberOfGameBans` includes non-CS2 titles and griefing bans — never proof of cheating on its own.
   - High HS%, high Aim Rating, or fast reaction time are **skill metrics**, never cheat evidence.
   - Official bans (`OFFICIAL_ENFORCEMENT`), third-party reputation (`THIRD_PARTY_REPUTATION`), and community reports (`COMMUNITY_REPORT`) must remain strictly separated rather than collapsed into a single "cheater score."
6. **Evidence-Based Coaching Psychology:** Aim-trainer scores measure mouse control but transfer poorly to live CS2 tactical decision-making; therefore StackForge measures progress strictly on real match outcomes, enforces single-focus weekly plans (`25 min/day` cap), uses process goals (controllable habits) rather than outcome goals ("rank up"), and keeps teammate commendations positive-only to reward IGLs and support players.

---

## 4. How the Project Was Built & Key Takeaways

1. **Start with a real constraint, not hype:** Instead of trying to build a generic AI app first, StackForge solved a concrete problem (unbalanced 10-man CS2 nights) with exact math (`126` splits) and deterministic rules before considering optional LLMs (Phase 5).
2. **Keep the architecture simple until scale forces complexity:** A single modular monolith + SQLite/Postgres + `ProcessPoolExecutor(1)` + `asyncio` background tasks eliminated Redis, Celery, and microservice boilerplate while remaining container-ready.
3. **Treat external APIs as untrusted and ephemeral:** Every provider has explicit `NOT_CONFIGURED` / `RATE_LIMITED` / `STALE` states, strict schema clamping, and cached fallbacks so the app never bricks when an upstream API is down or keyless.
4. **Verify every security & quality claim with automated gates:** Unit tests, integration tests, static analysis (`ruff`, `bandit`), typechecking (`tsc`), and accessibility E2E (`Playwright` + `axe-core`) caught real issues early (event-loop blocking during PBKDF2, privacy leaks in finalized share slugs, Windows temp-file locks, and select accessibility labels).

---

## 5. Future Learning & Extension Ideas

- **Phase 4 (Tick-Level Mechanics & WPA):** Extract tick-by-tick velocity, crosshair-to-head angle, and bomb/economy/alive state from stored `.dem` files with `awpy`/`demoparser2` to train a logistic/gradient-boosted Win Probability Added (WPA) model.
- **Phase 5 (Grounded AI Coach):** Add an optional BYO-key LLM narrator constrained by a post-generation numeric verifier that rejects any response citing stats not present in the deterministic JSON input.
- **Cloud Object Storage & Webhooks:** Move raw `.dem` blobs from local/ephemeral disk to S3/Cloudflare R2, add Discord lineup webhooks, and test live MatchZy + Render + Neon production telemetry.
