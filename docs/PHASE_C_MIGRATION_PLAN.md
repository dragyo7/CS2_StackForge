# StackForge — Phase C3 Optional Database Migration Plan (Awaiting Approval)

**Status:** Proposal Only — **NOT APPLIED** (Phase C3 currently runs with zero schema changes).  
**Live DB Preservation:** `backend/stackforge.db` has not been modified.

---

## 1. Current Phase C3 Design (Zero-Migration Deterministic Replay)

In the current Phase C implementation ([match_result_service.py](file:///d:/CS2_StackForge/backend/app/services/match_result_service.py)), Private Community Elo ratings, `elo_confidence`, `elo_uncertainty`, `elo_tier`, `peak_elo`, `last_elo_delta`, and `mvp_count` are computed deterministically on read by replaying chronological `MatchResult` rows alongside `AuditEvent` records (`MATCH_RESULT_CORRECTION`, `MATCH_RESULT_VOID`, `MATCH_PLAYER_STATS`, `COMMUNITY_ELO_ADJUST`).

This satisfies all C3/C4 requirements (duplicate protection, moderator voiding, bounded adjustments, auditable history, and separation from external FACEIT/Premier ratings) without altering existing tables in `backend/stackforge.db` or PostgreSQL.

---

## 2. Proposed Future Migration (For High-Volume Communities Only)

Should a community exceed ~2,000 recorded matches where chronological replay becomes measurable on `GET /api/standings/community`, the following additive schema migration is proposed:

### Forward Schema Changes (`backend/app/migrations.py`)
1. Add nullable/defaulted columns on `community_players`:
   - `community_elo FLOAT DEFAULT 1000.0`
   - `community_elo_peak FLOAT DEFAULT 1000.0`
   - `community_elo_matches INTEGER DEFAULT 0`
   - `community_elo_updated_at TIMESTAMP NULL`
2. Add additive audit table `community_elo_events`:
   - `id VARCHAR(36) PRIMARY KEY`
   - `community_id VARCHAR(36) NOT NULL`
   - `community_player_id VARCHAR(36) NOT NULL`
   - `room_id VARCHAR(36) NULL`
   - `event_type VARCHAR(32) NOT NULL` (`MATCH_WIN`, `MATCH_LOSS`, `MATCH_TIE`, `VOID_REVERT`, `MODERATOR_ADJUST`)
   - `delta FLOAT NOT NULL`
   - `rating_after FLOAT NOT NULL`
   - `reason TEXT NOT NULL`
   - `created_at TIMESTAMP NOT NULL`

### Backfill & Verification Procedure
1. Create an encrypted/verified pre-migration backup (`backend/scripts/backup_db.py`).
2. Apply additive `ALTER TABLE` / `CREATE TABLE IF NOT EXISTS` statements inside a transaction.
3. Run deterministic replay against existing `MatchResult` + `AuditEvent` rows to populate `community_elo_events` and update `community_players`.
4. Verify exact parity between materialized columns and `compute_community_standings` output.

### Rollback Plan
1. Keep replay fallback in `match_result_service.py` behind a feature toggle.
2. On SQLite/PostgreSQL, either stop reading the cached columns or restore from the pre-migration snapshot verified in step 1 (no destructive column drops required during rollback).

**Approval Required:** Do not execute this migration against `backend/stackforge.db` or production databases without explicit operator approval.
