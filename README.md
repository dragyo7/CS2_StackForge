<div align="center">

# ⚔️ StackForge

**Fair, explainable 5v5 teams for private CS2 nights, plus a coach that helps every player get better.**

[![CI](https://github.com/dragyo7/CS2_StackForge/actions/workflows/ci.yml/badge.svg)](https://github.com/dragyo7/CS2_StackForge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=black)
![Tests](https://img.shields.io/badge/tests-90%20backend%20%7C%208%20frontend%20%7C%20E2E-22c55e)

<img src="docs/screenshots/match-room.png" alt="StackForge match room: two balanced CS2 teams with swap controls and an explanation of why the matchup is fair" width="900">

</div>

---

## Why StackForge?

Picking teams for a private 10-player CS2 game usually means arguing, guessing, and a lopsided 13–2. StackForge replaces that with data:

- **Balances teams from real numbers.** It tries all **126 possible 5v5 splits** and picks the fairest one, using stats from your own match demos, ratings learned from your recorded results, and public CS2 stats.
- **Explains every decision.** Each proposal says *why* it's fair. You can swap, lock and regenerate before you finalize.
- **Helps players improve.** After a few matches, each player gets a diagnosis like *"You died untraded in 62 of 79 deaths (78%) vs community 62%"*, a weekly practice plan with free drills, and progress tracking.

> Random maps only: there is no map picker or veto. Map history is used only to keep teams robust across the map pool.

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🏆 Skill ratings from real results
OpenSkill (Plackett-Luce) ratings learned from your community's recorded matches, with round margin factored in. Proposals show **"Win chance A 52% • B 48%"**, and an honest backtest (Brier score, log loss, calibration) tells you whether the predictions beat a coin flip.

<img src="docs/screenshots/ratings.png" alt="Ratings tab with prediction backtest and leaderboard">

</td>
<td width="50%" valign="top">

### 🌱 Player growth coach
Sample-gated findings (40+ rounds) ranked by how much each weakness costs rounds, one-focus weekly plans with process goals, free drills (aim_botz, prefire, Yprac maps), a demo-review checklist, and trend lines. Positive-only teammate commendations recognise support and IGL play.

<img src="docs/screenshots/growth.png" alt="Growth tab with findings, weekly plan and trend sparklines">

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🎬 Demo pipeline
Upload `.dem`, `.dem.bz2` or `.zip` files, or let a **MatchZy** server push them automatically. Demos are parsed with **awpy 3.4** in an isolated worker process: ADR, KAST, opening duels, trades, utility and clutches. Chat is never read.

<img src="docs/screenshots/demos.png" alt="Demos tab with parsed demo list and scoreboard">

</td>
<td width="50%" valign="top">

### 📊 Player stats & integrity
Canonical SteamID64 identities, source-labelled stats (Steam, FACEIT, Leetify, community demos), side-by-side comparison, and **separated** integrity signals. Official bans, third-party reputation and community reports are never merged into a "cheater" verdict.

<img src="docs/screenshots/player-stats.png" alt="Player stats tab with source-labelled metrics">

</td>
</tr>
</table>

**Also included:** invite-only multi-community accounts · CSV/XLSX/Google Sheets roster import · shareable finalized lineups · disputed-result voiding · Leetify-compliant 8-hour data retention · backups and Postgres migration scripts · WCAG-checked UI.

---

## 🔁 How a match night works

```mermaid
flowchart LR
    A[Pick 10 players] --> B[Generate teams<br/>126 splits scored]
    B --> C{Happy?}
    C -- swap / lock / regenerate --> B
    C -- yes --> D[Finalize & share lineup]
    D --> E[Play on a random map]
    E --> F[Record score]
    E --> G[Upload .dem<br/>or MatchZy auto-upload]
    F --> H[OpenSkill ratings update]
    G --> I[Per-player demo stats]
    H --> B
    I --> B
    I --> J[Growth: findings → weekly plan → next match tests it]
```

Each team proposal combines four signals, weighted by how much data backs them:

| Signal | Source | What it adds |
|---|---|---|
| Composite strength | Demo stats, Steam/FACEIT/Leetify metrics | Aim, utility, positioning, entry, trade, clutch, consistency |
| Outcome rating | Your recorded results (OpenSkill) | Predicted win chance pushed toward 50/50 |
| Role balance | Derived role profiles | Avoids five entry-fraggers on one side |
| Map robustness | Per-map history | Teams stay fair across the active pool (now incl. Cache) |

---

## 🧱 Architecture

```mermaid
flowchart TB
    subgraph Client["React + TypeScript (Vite)"]
        UI[Match Room · Players · Stats · Ratings · Growth · Demos · Community]
    end
    subgraph API["FastAPI backend"]
        AUTH[Auth: HttpOnly cookies + CSRF<br/>invite-only signup]
        OPT[126-partition optimizer]
        RATE[OpenSkill outcome ratings]
        GROW[Growth service]
        DEMO[Demo ingest]
        RET[Leetify retention sweep]
        PROV[Provider clients]
    end
    subgraph Workers["Isolated process pool"]
        AWPY[awpy 3.4 parser]
    end
    DB[(SQLite locally<br/>Postgres hosted)]
    EXT[Steam · FACEIT · Leetify · CSWatch]
    MZ[MatchZy CS2 server]

    UI <-->|REST /api| AUTH
    DEMO --> AWPY
    MZ -->|token-protected upload| DEMO
    OPT & RATE & GROW & DEMO & RET --> DB
    PROV -->|read-only| EXT
```

| Layer | Tech |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy, OpenSkill, awpy 3.4 (Rust/Polars), httpx |
| Frontend | React, TypeScript, Vite, lucide icons |
| Data | SQLite (local) · PostgreSQL / Neon (hosted) |
| Quality | pytest (90), Vitest (8), Playwright + axe-core E2E, ruff, Bandit, pip-audit, GitHub Actions |
| Deploy | Docker (single container) · Render blueprint (`render.yaml`) |

---

## 🚀 Quick Start

Requirements: **Python 3.12** and **Node 24**, or just **Docker**.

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

`LOCAL` mode needs no account, but only from the same computer. Requests from other devices get `401` until you enable auth.

### Option C: Docker (single container, auth on by default)

```bash
docker build -t stackforge .
docker run -d --name stackforge -p 8001:8001 -v stackforge-data:/app/data \
  -e STACKFORGE_OWNER_BOOTSTRAP_TOKEN=pick-a-long-secret \
  stackforge
```

Open `http://localhost:8001` and sign up with the bootstrap token as the invite code (you become `OWNER`). Then create invite codes for friends in the **Community** tab. Data and demos persist in the `stackforge-data` volume. For a public deployment, use Postgres (`DATABASE_URL`) with `STACKFORGE_RUNTIME_MODE=HOSTED_FREE`; see [render.yaml](render.yaml) and the [Operations Guide](docs/OPERATIONS.md).

### First run

1. **Match Room → Load Demo 10 & Fill** loads fake players, so you can generate, swap and finalize teams immediately.
2. **Players**: add friends by SteamID64 or profile URL, or import a CSV/XLSX/Google Sheet.
3. After each match, **record the result** (feeds Ratings) and **upload the `.dem`** on the Demos tab (feeds stats and Growth).
4. *(Optional)* Add `STEAM_API_KEY` / `FACEIT_API_KEY` in **Ops & Keys** or `backend/.env` for official ban checks and FACEIT stats.

---

## ⚙️ Configuration

See [backend/.env.example](backend/.env.example) and [render.yaml](render.yaml) for every option.

| Variable | Purpose |
|---|---|
| `STACKFORGE_RUNTIME_MODE` | `LOCAL` (default; SQLite; no-login access only from this computer) or `HOSTED_FREE` (Postgres + required auth) |
| `STACKFORGE_REQUIRE_AUTH` | `1` to require accounts in `LOCAL` mode (default in the Docker image) |
| `DATABASE_URL` | SQLite path or `postgresql://…` |
| `STACKFORGE_SIGNUP_MODE` | `invite_only` (default when auth is required) or `open` |
| `STACKFORGE_OWNER_BOOTSTRAP_TOKEN` | Secret the first `OWNER` signs up with |
| `STACKFORGE_LEETIFY_IN_BALANCER` | `1` (default) or `0` to keep Leetify metrics out of balancing |
| `STACKFORGE_MAP_POOL` | Comma-separated pool override (default Active Duty incl. `cache`) |
| `STACKFORGE_DEMO_UPLOAD_TOKEN` | Shared secret for `POST /api/demos/matchzy` (unset = disabled) |
| `STACKFORGE_MAX_DEMO_MB` · `STACKFORGE_DEMO_DIR` · `STACKFORGE_DEMO_PARSE_TIMEOUT` | Demo size cap, storage folder, parser timeout (default 180 s) |

---

## 🗺️ Roadmap

| Phase | Status | What it delivers |
|---|---|---|
| **Phase 0: Security & CI** | ✅ Shipped | Invite-only hosted signup with bootstrap token, HttpOnly cookie sessions, loopback-only local mode, real-player DB removed from git, Cache in map pool, full CI |
| **Leetify compliance** | ✅ Shipped | 8-hour cache retention sweep, required attribution, balancer opt-out |
| **Phase 1: Outcome ratings** | ✅ Shipped | OpenSkill ratings from results, win-probability balancing, Brier/log-loss backtest |
| **Phase 2: Demo pipeline** | ✅ Shipped | Manual + MatchZy uploads, awpy parsing in isolated worker, first-party stats preferred by the balancer |
| **Phase 3: Growth module** | ✅ Shipped | Findings vs community, weekly single-focus plans, progress tracking, commendations |
| **Phase 4: Advanced mechanics** | 🔜 Planned | Tick-level aim and movement metrics, plus round win-probability scoring (details below) |
| **Phase 5: AI coach** | 🔜 Planned | Optional LLM-written practice plans grounded in computed stats (details below) |

### Phase 4: Advanced mechanics (planned)

Built on awpy/demoparser2 tick data from the demos StackForge already stores:

- **Counter-strafe %**: share of rifle shots fired below ~34% of max speed.
- **Time to damage**: median time from first seeing an enemy to dealing damage (excluding events over 1 s).
- **Crosshair placement**: median angle between the crosshair and the enemy's head at first sight.
- **Round win-probability model**: trained on community demos (economy, players alive, bomb state) to score each kill and death by how much it moved the round (WPA), a fairer "impact" stat than K/D.
- New drills in the Growth tab tied to each mechanic, and these metrics added to the balancer's aim and positioning dimensions.

### Phase 5: AI coach (planned)

An optional layer on top of the deterministic Growth engine. It never invents numbers:

- The backend computes the findings, picks the drills from a fixed catalogue, and sends a compact JSON summary to an LLM.
- The LLM only **orders and explains** the plan in friendly language. Every number in its output is checked against the input, and the plan is rejected if one doesn't match.
- Weekly check-ins ("you hit 3 of 4 sessions; opening duels went from 29% → 35%"), with role-specific tips for entry, AWP, support, lurker and IGL.
- Off by default, bring-your-own API key, with no player data stored by the model provider.

### Also on the list

Live MatchZy server testing · Render + Neon staging run · object storage (S3/R2) for raw demos · Discord webhook for finalized lineups · deeper Playwright coverage of hosted signup and Growth flows.

---

## ⚠️ Known limitations

- **External APIs are optional.** Without `STEAM_API_KEY` there are no official ban checks or vanity-URL resolution, and without `FACEIT_API_KEY` there are no FACEIT stats. Keyless Leetify is rate-limited.
- **Not yet tested live:** a MatchZy dedicated-server upload, a Render + Neon deployment, and a full Docker image build (the container's settings are verified by tests and a simulated run).
- **Render free tier:** the disk is ephemeral (parsed stats persist in Postgres, raw `.dem` files may not). Memory peaked at ~392 MB of 512 MB on a 213 MiB demo.
- **CSWatch** terms are still `CLARIFICATION_REQUIRED`, so it runs keyless under a 25 req/min cap.
- **API-key vault** (DPAPI) is Windows-only. On Linux/Docker, use environment variables.

---

## 📚 Documentation

- [Architecture, Metrics, Matchmaking & Trust Model](docs/ARCHITECTURE.md)
- [Development, Requirements, Fast Local Run & Testing](docs/DEVELOPMENT.md)
- [Technologies, Engineering Techniques & CS2 Domain Guide](docs/LEARNING_AND_CRAFT_GUIDE.md)
- [Roadmap & Future Plans](docs/MASTER_ROADMAP.md)
- [External Integrations, Credentials & Compliance](docs/INTEGRATIONS.md)
- [Operations, Launcher, Backups & Troubleshooting](docs/OPERATIONS.md)
- [Security Hardening](docs/SECURITY_HARDENING.md) · [Deployment](docs/DEPLOYMENT.md) · [Backup & Recovery](docs/BACKUP_AND_RECOVERY.md)

<sub>Screenshots use a fictional sample community.</sub>

---

## 📄 License

[MIT](LICENSE) © 2026 Abhyudaya Aware ([@dragyo7](https://github.com/dragyo7)).
StackForge is a fan-made community tool. It is not affiliated with Valve, FACEIT or Leetify. Counter-Strike is a trademark of Valve Corporation.
