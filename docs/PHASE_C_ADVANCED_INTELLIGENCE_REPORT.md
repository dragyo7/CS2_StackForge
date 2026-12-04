# StackForge — Phase C Advanced CS2 Intelligence Report

**Repository:** `D:\CS2_StackForge`  
**Phase C Scope:** Map-Specific Intelligence (`C1`), Player Chemistry (`C2`), Private Community Elo (`C3`), Match History & MVPs (`C4`), CS2 Demo Parser Evaluation & Safe Upload Pipeline (`C5`), Verification (`C6`).

---

## 1. Completed Features

### C1 — Map-Specific Player Intelligence
- Implemented `compute_player_map_intelligence` in [intelligence_service.py](file:///d:/CS2_StackForge/backend/app/services/intelligence_service.py) and exposed `GET /api/players/{player_id}/intelligence` in [players.py](file:///d:/CS2_StackForge/backend/app/routes/players.py).
- Aggregates recorded `PlayerMatchRecord` rows per CS2 map alongside internal community match history, returning win rate, average ADR, K/D, HS%, Leetify rating, Bayesian-shrunk `map_delta`, confidence score, and recent progression.
- **Anti-overfitting & No Forced Map Picks:** Maps with fewer than `3` matches (`MIN_MAP_SAMPLE_THRESHOLD = 3`) are marked `INSUFFICIENT` with `win_rate: null` and zero confidence inflation; `map_policy_note` preserves StackForge's random-map policy.
- Rendered in [PlayerStatsView.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerStatsView.tsx) with sample-gating messaging.

### C2 — Player Chemistry
- Implemented `compute_community_chemistry` in [intelligence_service.py](file:///d:/CS2_StackForge/backend/app/services/intelligence_service.py) and exposed `GET /api/community/chemistry` in [rooms.py](file:///d:/CS2_StackForge/backend/app/routes/rooms.py).
- Computes duo metrics exclusively from historical same-team `MatchResult` compositions (excluding voided matches): `shared_matches`, `wins`, `losses`, `ties`, `avg_round_diff`, round-diff consistency, and confidence.
- **Anti-overfitting & Uncertainty Gating:** Pairs with `< 3` shared matches return `chemistry_score: null` and `confidence_tier: "INSUFFICIENT"`. Never infers chemistry from usernames or missing stats.
- Rendered per-player in [PlayerStatsView.tsx](file:///d:/CS2_StackForge/frontend/src/components/PlayerStatsView.tsx) and community-wide in [CommunityHubView.tsx](file:///d:/CS2_StackForge/frontend/src/components/CommunityHubView.tsx).

### C3 & C4 — Private Community Elo, Tamper Protection, Match History & MVPs
- Enhanced [match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py), [schemas.py](file:///d:/CS2_StackForge/backend/app/schemas.py), and [rooms.py](file:///d:/CS2_StackForge/backend/app/routes/rooms.py):
  - **Duplicate & Invalid Score Protection:** Rejects `0-0` scores (`422`) and duplicate submissions (`409 Conflict`) unless an authenticated host/moderator submits `allow_moderator_correction=True` with a non-empty `correction_reason`.
  - **Moderator Controls:** Added `POST /api/rooms/{room_id}/result/void` (`void_match_result`) and `POST /api/community/elo/adjust` (`record_moderator_elo_adjustment`, bounded `[-250, +250]`, audit-logged). Voided matches are excluded from Elo, standings, and chemistry.
  - **Separate Community Elo Model:** Team-expected K-factor Elo starting at `1000.0`, reporting `elo_confidence`, `elo_uncertainty`, `elo_tier` (`UNRANKED`, `CALIBRATING`, `ESTABLISHED`, `VETERAN`), `peak_elo`, `last_elo_delta`, and `mvp_count` while remaining strictly isolated from Valve Premier CSR and FACEIT Elo.
  - **Zero-Migration Replay:** Implemented without altering live `backend/stackforge.db` (see [PHASE_C_MIGRATION_PLAN.md](file:///d:/CS2_StackForge/docs/PHASE_C_MIGRATION_PLAN.md) for optional future materialization).
  - **Match History & Deterministic MVPs:** Added `POST /api/rooms/{room_id}/player-stats` (`record_match_player_stats`) and `GET /api/community/matches` (`get_community_matches`) with `team_a`, `team_b`, and real-scoreboard MVP derivation (`mvp: null` when no real post-match stats exist — MVPs are never fabricated).
- Rendered in [MatchRoomView.tsx](file:///d:/CS2_StackForge/frontend/src/components/MatchRoomView.tsx) and [CommunityHubView.tsx](file:///d:/CS2_StackForge/frontend/src/components/CommunityHubView.tsx).

### C5 — CS2 Demo Analysis Evaluation & Safe Isolated Pipeline
- Implemented [demo_service.py](file:///d:/CS2_StackForge/backend/app/services/demo_service.py) and `POST /api/demos/analyze` in [platform.py](file:///d:/CS2_StackForge/backend/app/routes/platform.py) (`require_admin`):
  - Rejects path-traversal filenames, non-`.dem`/`.dem.bz2` extensions (`422`), Source 1 `HL2DEMO` demos (`422`), invalid magic headers (`422`), malformed `.bz2` streams (`422`), and oversized uploads/decompression bombs (`413`).
  - Validates Source 2 CS2 `PBDEMS2` header and SHA-256 checksum.
  - Executes parsing inside an isolated `ProcessPoolExecutor(max_workers=1)` worker and returns `status: "PARSER_NOT_INSTALLED"` honestly without fabricating stats when neither `demoparser2` nor `awpy` is installed.

#### Library Evaluation: `demoparser2` vs `awpy`
| Criterion | `demoparser2` | `awpy` |
|---|---|---|
| License | MIT | MIT |
| Core Runtime | Rust Python extension (`PyO3`) | Python wrapper over `demoparser2` + `polars` / analytics deps |
| Memory Footprint (512 MB container) | **Low** (streaming Rust event/tick parsing) | **Higher** (pulls `polars`/dataframe allocations in constrained Free tiers) |
| Stability for Scoreboard/Map Extraction | Mature for CS2 `PBDEMS2` headers, kills, ADR, round wins | Richer tactical analytics (heatmap/economy), heavier install |
| **Recommendation** | **Recommended (`demoparser2`)** when approved for production demo ingestion | Optional offline batch analytics only |

**Approval Gate Honored:** Neither `demoparser2` nor `awpy` was installed (`pip install` skipped per Phase C5 constraint).

---

## 2. Verification Evidence

- **Backend Lint:** `.venv\Scripts\ruff.exe check app tests` -> `All checks passed!`
- **Backend Security Scan:** `.venv\Scripts\bandit.exe -r app -c pyproject.toml -q` -> `0` issues
- **Backend Test Suite:** `.venv\Scripts\pytest.exe -v --tb=short` -> `55 passed, 1 warning in 21.55s` (`test_phase_c_intelligence.py` + all prior Phase 0/A/B suites)
- **Frontend TypeScript:** `npx tsc --noEmit --noUnusedLocals` -> `0` errors
- **Frontend Unit Tests:** `npm run test` -> `Test Files 3 passed (3) | Tests 8 passed (8)`
- **Frontend Production Build:** `npm run build` -> succeeded (`✓ built in 2.21s`)
- **Playwright E2E + Axe Accessibility:** `npx playwright test --reporter=list` -> `1 passed (8.3s)`
- **Live Database Integrity:** `backend/stackforge.db` untouched.
