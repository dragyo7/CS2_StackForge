"""Leetify data retention, enforcing the Leetify public API developer guidelines.

Leetify's guidelines allow caching API responses for at most 8 hours and forbid building
historical datasets from them. StackForge therefore treats every Leetify-derived value as a
short-lived cache:

- provider snapshots, stat snapshots and match records from Leetify are deleted once older
  than the cache window;
- Leetify-derived fields on community players are cleared when that player's newest
  Leetify fetch is older than the window (they come back on the next refresh);
- raw Leetify fields inside stored team-generation input snapshots are scrubbed once the
  generation is older than the window.

Seeded demo players hold fabricated data and are left untouched.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import CommunityPlayer, PlayerMatchRecord, PlayerStatSnapshot, ProviderSnapshot, TeamGeneration

logger = logging.getLogger("stackforge.leetify_retention")

LEETIFY_MAX_CACHE_SECONDS = 8 * 3600
RETENTION_SWEEP_INTERVAL_SECONDS = 3600

# Raw Leetify fields that may appear in stored generation input snapshots.
LEETIFY_SNAPSHOT_KEYS = (
    "leetify_rating",
    "aim_rating",
    "utility_rating",
    "positioning_rating",
    "preaim",
    "reaction_time_ms",
    "spotted_accuracy",
    "spray_accuracy",
)

_sweeper_task: asyncio.Task | None = None


def leetify_in_balancer_enabled() -> bool:
    """Whether cached Leetify values may feed the team balancer.

    Default on, to keep existing behaviour. Leetify's guidelines forbid rescaling or
    recalculating its metrics; set STACKFORGE_LEETIFY_IN_BALANCER=0 unless you have Leetify's
    written permission for this use.
    """
    raw = (os.getenv("STACKFORGE_LEETIFY_IN_BALANCER") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _as_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def enforce_leetify_retention(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Delete or clear Leetify-derived data older than the 8-hour cache window."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=LEETIFY_MAX_CACHE_SECONDS)
    # SQLite stores naive UTC datetimes in this project; compare with a naive cutoff there.
    naive_cutoff = cutoff.replace(tzinfo=None)
    dialect = db.get_bind().dialect.name
    cmp_cutoff = naive_cutoff if dialect == "sqlite" else cutoff

    latest_rows = db.execute(
        select(ProviderSnapshot.player_id, func.max(ProviderSnapshot.fetched_at))
        .where(ProviderSnapshot.provider == "leetify")
        .group_by(ProviderSnapshot.player_id)
    ).all()
    latest_by_player = {pid: _as_aware(ts) for pid, ts in latest_rows}

    players_with_leetify = set(latest_by_player)
    players_with_leetify |= set(
        db.scalars(select(PlayerMatchRecord.player_id).where(PlayerMatchRecord.provider == "leetify").distinct())
    )
    stale_players = {
        pid for pid in players_with_leetify if latest_by_player.get(pid) is None or latest_by_player[pid] < cutoff
    }

    cleared_players = 0
    if stale_players:
        cps = db.scalars(
            select(CommunityPlayer).where(
                CommunityPlayer.player_id.in_(stale_players), CommunityPlayer.is_seeded.is_(False)
            )
        ).all()
        for cp in cps:
            changed = False
            for attr in ("leetify_rating", "aim_rating", "utility_rating", "positioning_rating"):
                if getattr(cp, attr) is not None:
                    setattr(cp, attr, None)
                    changed = True
            if cp.premier_source == "leetify_public_api":
                cp.premier_rating = None
                cp.premier_source = None
                changed = True
            cleared_players += int(changed)

        match_del = db.execute(
            delete(PlayerMatchRecord).where(
                PlayerMatchRecord.provider == "leetify", PlayerMatchRecord.player_id.in_(stale_players)
            )
        ).rowcount
    else:
        match_del = 0

    snap_del = db.execute(
        delete(ProviderSnapshot).where(ProviderSnapshot.provider == "leetify", ProviderSnapshot.fetched_at < cmp_cutoff)
    ).rowcount
    stat_del = db.execute(
        delete(PlayerStatSnapshot).where(
            PlayerStatSnapshot.provider == "leetify",
            PlayerStatSnapshot.is_sample_demo.is_(False),
            PlayerStatSnapshot.captured_at < cmp_cutoff,
        )
    ).rowcount

    scrubbed = 0
    old_gens = db.scalars(select(TeamGeneration).where(TeamGeneration.created_at < cmp_cutoff)).all()
    for gen in old_gens:
        try:
            snapshot = json.loads(gen.input_snapshot_json or "[]")
        except json.JSONDecodeError:
            continue
        dirty = False
        for item in snapshot if isinstance(snapshot, list) else []:
            for key in LEETIFY_SNAPSHOT_KEYS:
                if isinstance(item, dict) and item.get(key) is not None:
                    item[key] = None
                    dirty = True
        if dirty:
            gen.input_snapshot_json = json.dumps(snapshot)
            scrubbed += 1

    db.commit()
    result = {
        "provider_snapshots_deleted": snap_del or 0,
        "stat_snapshots_deleted": stat_del or 0,
        "match_records_deleted": match_del or 0,
        "players_cleared": cleared_players,
        "generations_scrubbed": scrubbed,
    }
    if any(result.values()):
        logger.info("Leetify retention sweep: %s", result)
    return result


async def _sweeper_loop() -> None:
    from app.database import SessionLocal

    try:
        while True:
            await asyncio.sleep(RETENTION_SWEEP_INTERVAL_SECONDS)
            try:
                with SessionLocal() as db:
                    enforce_leetify_retention(db)
            except Exception:  # keep the sweeper alive; next tick retries
                logger.exception("Leetify retention sweep failed")
    except asyncio.CancelledError:
        return


def start_retention_sweeper() -> None:
    global _sweeper_task
    loop = asyncio.get_running_loop()
    if _sweeper_task is not None and not _sweeper_task.done() and _sweeper_task.get_loop() is loop:
        return
    _sweeper_task = asyncio.create_task(_sweeper_loop(), name="stackforge-leetify-retention")


async def stop_retention_sweeper() -> None:
    global _sweeper_task
    task = _sweeper_task
    _sweeper_task = None
    if task is not None and not task.done():
        task.cancel()
        if task.get_loop() is not asyncio.get_running_loop():
            return  # started by another event loop (e.g. nested test clients); cancel only
        try:
            await task
        except asyncio.CancelledError:
            pass
