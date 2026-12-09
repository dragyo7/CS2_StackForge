# StackForge — CS2 Private 5v5 Match Organizer

> **Status: Finished (V2 Core + Phases A–E + Upgrades 1–5 Merged) — Room for More**  
> All core local/hosted match-organizing flows, Leetify retention compliance, OpenSkill outcome ratings, `awpy` CS2 demo pipeline, and player growth module are implemented, CI-verified, and merged to `main`. See [What Is Not Working / Known Limitations](#what-is-not-working--known-limitations) and [Room for More](#room-for-more) below for unconfigured external dependencies, untested live integrations, and planned improvements.

StackForge helps a private CS2 community select ten players, inspect source-qualified player statistics and separated integrity signals, generate explainable 5v5 teams across random maps, negotiate swaps/remakes, finalize a shareable lineup, record match outcomes, parse CS2 `.dem` replays, and track individual player growth.

---

## Core Guarantees

- **Random maps only:** No map picker, map veto, or pre-match map recommendation exists; historical map statistics act strictly as internal pool-robustness inputs (default Active Duty pool replaces `de_overpass` with `de_cache`, overridable via `STACKFORGE_MAP_POOL`).
- **Real data over manual ratings:** Matchmaking (`norm_v2` / `stackforge_126_v2`) prefers first-party community demo rollups, OpenSkill outcome ratings, and fetched CS2 statistics, leaving unavailable metrics as explicit unknowns (`None`) rather than zeroes or manual ratings.
- **Separated integrity evidence:** Official enforcement (`Steam GetPlayerBans`, FACEIT bans), third-party reputation (`CSWatch`, currently `CLARIFICATION_REQUIRED`), community reports, and moderator reviews remain distinct; no stat anomaly or third-party score equals a cheat verdict or Valve Trust Factor.
- **Read-only integrations:** StackForge never injects into CS2, reads game memory, automates Valve queues, or scrapes Cloudflare-gated/prohibited websites.

---

## Does It Work? (Verified Features)

### Basic 5v5 Match-Organizing Workflow
- **Player registry & identity:** Add/edit/archive players, parse canonical `SteamID64` / `/profiles/` URLs with duplicate prevention, and import rosters from CSV, XLSX, or public Google Sheets CSV links.
- **Match Room & 126-partition balancer:** Seed 10 demo players (`Load Demo 10 & Fill`) or pick any 10 players, enforce lock/pair constraints, generate deterministic 5v5 splits with role/form/map-pool explanations, swap/regenerate, finalize shareable lineups, record match results, and void/reconcile disputed results.
- **Multi-community & invite-only auth:** Supports `LOCAL` dev mode and `HOSTED_FREE` mode (`STACKFORGE_SIGNUP_MODE=invite_only` default when auth is required). First `OWNER` signup requires `STACKFORGE_OWNER_BOOTSTRAP_TOKEN`; subsequent signups require a valid community invite code. Sessions use `HttpOnly` cookies + CSRF tokens (no `localStorage` bearer tokens).

### Upgrades 1–5 (Merged)
- **Leetify compliance (`leetify_retention.py`):** Automatically purges cached Leetify snapshots and derived player fields older than 8 hours (startup, hourly, and pre-generation), renders the `"Data Provided by Leetify"` attribution footer, exposes `leetify_cache_max_hours: 8` on `/api/health`, and supports `STACKFORGE_LEETIFY_IN_BALANCER=0` to exclude Leetify metrics from balancing.
- **Outcome ratings (`outcome_rating.py`, Ratings tab):** Learns OpenSkill Plackett-Luce ratings from recorded match outcomes (factoring round margin), adds win-probability balancing (`Win chance A x% • B y%` on proposals), and provides `/api/ratings` with a cautious `mu - 3*sigma` leaderboard plus sequential historical Brier/log-loss calibration backtesting.
- **Community demo pipeline (`demo_ingest_service.py`, `demo_parser.py`, Demos tab):** Streams `.dem`, `.dem.bz2`, and `.zip` uploads (PBDEMS2 header check, SHA-256 deduplication, configurable size cap), parses them in an isolated single-worker process pool using `awpy==3.4.0` (chat never read, bots skipped), links rows to community players by `SteamID64`, updates a rolling 10-demo `community_demo` balancer snapshot, and renders per-demo scoreboards (ADR, KAST, opening K/D, untraded deaths, utility, clutches).
- **Player growth module (`growth_service.py`, Growth tab):** Produces sample-gated (40+ rounds) findings (`X of N (Y%) vs community Z%`) ranked by gap × win-correlation weight, single-focus weekly practice plans (`Build my plan`) with process goals, 3-match targets, minute-capped drills, and review checklists, per-demo sparklines, and positive-only teammate commendations in finalized rooms.

### Verification Snapshot (Merged `main`)
- **Backend (`pytest`):** 86 passed, 0 failed (`ruff`, `bandit`, `pip check`, `pip-audit`, and committed-DB guard all clean).
- **Frontend (`vitest`, `tsc`, `vite build`):** `tsc --noEmit --noUnusedLocals` clean, 8 Vitest unit tests passed (3 files), production build clean.
- **Playwright E2E + `axe-core` WCAG gate:** 1 passed across all 11 app tabs (`Match Room`, `Players`, `Dashboard`, `Community`, `Player Stats`, `Ratings`, `Growth`, `Demos`, `Player Cards`, `Trust Watch`, `Ops & Keys`) + Leetify footer attribution, with 0 console/page errors and 0 critical/serious accessibility violations.
- **Live `HOSTED_FREE` smoke test:** Verified bootstrap token gating (`403` without/invalid token, `OWNER` with token), cookie persistence across refresh, invite-only `MEMBER` signup, 3 recorded matches -> Ratings calibration + proposal win-chance badges, 2 real CS2 Valve demos (`176.5 MiB` / 21 rounds in `~2.1s`, worker peak `233.7 MB`; `213.4 MiB` / 24 rounds in `~1.6s`, worker peak `272.6 MB`), Growth findings + weekly plan creation, and finalized-room commendation.

---

## What Is Not Working / Known Limitations

1. **Optional external API keys default to `NOT_CONFIGURED`:**
   - Keyless mode works out of the box (Steam XML, Leetify Public v3, CSWatch JSON, CSV/XLSX), **but** without `STEAM_API_KEY`, official Steam `GetPlayerBans` checks and vanity-URL resolution do not run (`Steam API key not configured`).
   - Without `FACEIT_API_KEY`, FACEIT ELO/stats lookups return `FACEIT API key not configured`.
   - Keyless Leetify Public v3 is subject to stricter HTTP `429` rate limits and returns `None` for `kast`.
2. **`/api/demos/analyze` is a quick, non-storing preview:**
   - It uses `demoparser2` when installed and otherwise falls back to the bundled `awpy` parser. Use the **Demos** tab / `POST /api/demos` to store stats that feed balancing and Growth.
3. **MatchZy live server upload is not tested end-to-end against CS2:**
   - `POST /api/demos/matchzy` is implemented and unit-tested, and returns `503` until `STACKFORGE_DEMO_UPLOAD_TOKEN` is set, but has **not** been tested live against a running CounterStrikeSharp + MatchZy dedicated server.
4. **Cloud deployment (`Render` + `Neon`) is not tested live:**
   - [Dockerfile](Dockerfile) and [render.yaml](render.yaml) are provided, but a live Render + Neon deployment has not been run from this repo.
   - `HOSTED_FREE` mode blocks SQLite unless `STACKFORGE_ALLOW_EPHEMERAL_SQLITE=1` is explicitly set; production hosting requires an external PostgreSQL `DATABASE_URL` (e.g., Neon).
   - Render's free container disk is ephemeral: parsed demo stats persist in Postgres, but raw `.dem` files stored on local disk can be lost on restart.
   - On Render's 512 MB free tier, combined uvicorn (`~120 MB` peak working set) + `awpy` worker (`~273 MB` peak working set on a 213 MiB Valve demo) totaled **~392 MB**, leaving ~120 MB headroom — unusually large overtime or 128-tick demos could approach the 512 MB limit.
5. **CSWatch API compliance remains `CLARIFICATION_REQUIRED`:**
   - CSWatch runs keyless under a local 25 req/min cap; no written clarification has been sent to or received from `support@cswatch.gg` regarding the `/developers` vs `/terms` §4 discrepancy.
6. **Non-Windows API key vault persistence:**
   - Reversible DPAPI secret storage is Windows-only; on Linux/Docker hosts, supply provider credentials via environment variables (`STACKFORGE_VAULT_KEY`, `STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY`).
7. **Automated Playwright E2E scope:**
   - [smoke.spec.ts](frontend/tests/e2e/smoke.spec.ts) verifies tab rendering, demo player seeding, footer attribution, and `axe-core` accessibility across all 11 tabs in `LOCAL` mode; it does not automate full `HOSTED_FREE` signup, Match Room scoring, or multi-hundred-MB `.dem` uploads inside Playwright.

---

## Room for More

- **Live MatchZy + CS2 dedicated server testing:** Verify `matchzy_demo_upload_url` against a live server and support automatic `room_id` linking via MatchZy match metadata.
- **Live Render + Neon staging verification & memory profiling:** Test hosted deployment end-to-end on Postgres and profile peak memory on 30+ round overtime / FACEIT demos (or offload raw `.dem` storage to S3/R2).
- **Deeper E2E test coverage:** Add Playwright specs covering `HOSTED_FREE` bootstrap/invite signup, match result recording -> Ratings calibration updates, and Growth plan progression.
- **Demo pipeline & UX enhancements:** Add automatic Growth plan progress notifications when new demos parse, and add optional Discord webhook posting for finalized lineups.
- **Optional git history scrub:** `backend/stackforge.db` is untracked on `main` (guarded in CI), though older commits still contain legacy snapshots if you ever choose to run `git filter-repo`.

---

## Quick Start

Requirements: **Python 3.12** and **Node 24** (or just **Docker**).

### Option A: Windows (one click)

Double-click [Start-StackForge.bat](Start-StackForge.bat) in the repo root, or run:

```powershell
./Start-StackForge.bat          # starts backend :8001 + frontend :5174 and opens the browser
./Start-StackForge.bat -Stop    # stops launcher-managed processes
```

Supports `-NoBrowser`, `-BackendPort <port>`, and `-FrontendPort <port>`.

### Option B: macOS / Linux (or Windows without the launcher)

```bash
git clone https://github.com/dragyo7/CS2_StackForge.git && cd CS2_StackForge

# Backend (terminal 1)
cd backend
python3.12 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000

# Frontend (terminal 2)
cd frontend
npm ci
npm run dev                                               # http://127.0.0.1:5173 (proxies /api to :8000)
```

`LOCAL` mode needs no account, but only from the same computer. Requests from other devices get `401` until you enable auth (below).

### Option C: Docker (single container, auth on by default)

```bash
docker build -t stackforge .
docker run -d --name stackforge -p 8001:8001 -v stackforge-data:/app/data \
  -e STACKFORGE_OWNER_BOOTSTRAP_TOKEN=pick-a-long-secret \
  stackforge
```

Open `http://localhost:8001`, sign up with the bootstrap token as the invite code (you become `OWNER`), then create invite codes for friends from the Community tab. SQLite data and uploaded demos persist in the `stackforge-data` volume. For a public deployment, use Postgres (`DATABASE_URL`) and `STACKFORGE_RUNTIME_MODE=HOSTED_FREE`; see [render.yaml](render.yaml) and the [Operations Guide](docs/OPERATIONS.md).

### First run

1. **Match Room → Load Demo 10 & Fill** loads fake players, so you can try generating, swapping and finalizing teams immediately.
2. **Players** adds your real friends (SteamID64 or profile URL), or imports a CSV/XLSX/Google Sheet.
3. After each match, **record the result** (this feeds Ratings) and **upload the `.dem`** on the Demos tab (this feeds stats and Growth).
4. *(Optional)* Add `STEAM_API_KEY` / `FACEIT_API_KEY` in Ops & Keys or `backend/.env` for official ban checks and FACEIT stats.

### Key Environment Variables

See [backend/.env.example](backend/.env.example) and [render.yaml](render.yaml) for all options:

| Variable | Purpose |
|---|---|
| `STACKFORGE_RUNTIME_MODE` | `LOCAL` (default dev/SQLite; no-login access only from this computer) or `HOSTED_FREE` (requires Postgres + auth) |
| `STACKFORGE_REQUIRE_AUTH` | `1` to require accounts in `LOCAL` mode (set by default in the Docker image) |
| `DATABASE_URL` | SQLite locally or external PostgreSQL URI (`postgresql://...`) when hosted |
| `STACKFORGE_SIGNUP_MODE` | `invite_only` (hosted default) or `open` |
| `STACKFORGE_OWNER_BOOTSTRAP_TOKEN` | Secret required by the first `OWNER` signup in `invite_only` mode |
| `STACKFORGE_LEETIFY_IN_BALANCER` | `1` (default) or `0` to exclude Leetify metrics from team balancing |
| `STACKFORGE_MAP_POOL` | Comma-separated map pool override (default includes `cache` instead of `overpass`) |
| `STACKFORGE_DEMO_UPLOAD_TOKEN` | Shared secret for `POST /api/demos/matchzy` (unset disables endpoint) |
| `STACKFORGE_MAX_DEMO_MB` / `STACKFORGE_DEMO_DIR` / `STACKFORGE_DEMO_PARSE_TIMEOUT` | Demo upload cap, raw storage directory, and worker parse timeout (default `180` s) |

For manual dev setup (`Python 3.12` / Node `24`), testing, and builds, see [Development Guide](docs/DEVELOPMENT.md); for hosted deployment, see [Operations Guide](docs/OPERATIONS.md).

---

## Maintained Documentation

- [Architecture, Metrics, Matchmaking & Trust Model](docs/ARCHITECTURE.md) — system boundaries, schema, canonical 24-metric registry, `norm_v2`/`stackforge_126_v2` engine, match lifecycle, outcome ratings, growth model, and REST endpoints.
- [Development, Dependencies, Commands & Testing](docs/DEVELOPMENT.md) — supported `Python 3.12` / Node `24` baseline, `requirements*.txt`, manual setup, `pytest` / `vitest` / Playwright commands, and acceptance checklist.
- [External Integrations, Credentials & Compliance](docs/INTEGRATIONS.md) — provider behaviour, official API checks, DPAPI/`backend/.env` keys, CSWatch `CLARIFICATION_REQUIRED` review, Leetify 8-hour retention, and `awpy` community demo pipeline.
- [Operations, Launcher, Backups & Troubleshooting](docs/OPERATIONS.md) — Windows launcher & PID isolation, DPAPI secret storage, runtime scheduler telemetry, backups/migrations, and troubleshooting.

---

## License

[MIT](LICENSE) © 2026 Abhyudaya Aware (dragyo7). StackForge is a fan-made community tool, not affiliated with Valve, FACEIT or Leetify. Counter-Strike is a trademark of Valve Corporation.
