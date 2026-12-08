from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.migrations import run_migrations
from app.models import (
    CommunityPlayer,
    MatchRoom,
    Player,
    PlayerMatchRecord,
    PlayerStatSnapshot,
    ProviderSnapshot,
    TeamGeneration,
)
from app.optimizer.normalizer import PlayerInput
from app.services import leetify_retention, player_service
from app.services.room_service import strip_leetify_inputs


@pytest.fixture()
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    run_migrations(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as db:
        yield db


def _player(db, comm_id, sid, *, seeded=False):
    p = Player(steam_id64=sid, identity_status="STEAM_RESOLVED")
    db.add(p)
    db.flush()
    cp = CommunityPlayer(
        community_id=comm_id,
        player_id=p.id,
        display_name=f"P{sid[-3:]}",
        leetify_rating=3.1,
        aim_rating=72.0,
        utility_rating=55.0,
        positioning_rating=60.0,
        premier_rating=18000,
        premier_source="leetify_public_api",
        faceit_elo=1900,
        is_seeded=seeded,
    )
    db.add(cp)
    db.flush()
    return p, cp


def _leetify_rows(db, player_id, fetched_at):
    db.add(ProviderSnapshot(player_id=player_id, provider="leetify", status="OK", summary_text="ok", payload_json="{}", fetched_at=fetched_at))
    db.add(PlayerStatSnapshot(player_id=player_id, provider="leetify", scope="profile", captured_at=fetched_at, is_sample_demo=False))
    db.add(PlayerMatchRecord(player_id=player_id, provider="leetify", external_match_id=f"m-{player_id[:6]}"))


def test_stale_leetify_data_is_purged_and_fresh_data_kept(session):
    db = session
    comm = player_service.get_or_create_default_community(db)
    now = datetime.now(timezone.utc)
    stale_p, stale_cp = _player(db, comm.id, "76561190000000001")
    fresh_p, fresh_cp = _player(db, comm.id, "76561190000000002")
    _leetify_rows(db, stale_p.id, (now - timedelta(hours=9)).replace(tzinfo=None))
    _leetify_rows(db, fresh_p.id, (now - timedelta(hours=1)).replace(tzinfo=None))
    db.commit()

    result = leetify_retention.enforce_leetify_retention(db, now=now)

    assert result["provider_snapshots_deleted"] == 1
    assert result["stat_snapshots_deleted"] == 1
    assert result["match_records_deleted"] == 1
    assert result["players_cleared"] == 1

    db.refresh(stale_cp)
    db.refresh(fresh_cp)
    assert stale_cp.leetify_rating is None and stale_cp.aim_rating is None
    assert stale_cp.premier_rating is None and stale_cp.premier_source is None
    assert stale_cp.faceit_elo == 1900  # FACEIT data is not Leetify's to expire
    assert fresh_cp.leetify_rating == 3.1
    remaining = db.scalars(select(ProviderSnapshot.player_id).where(ProviderSnapshot.provider == "leetify")).all()
    assert remaining == [fresh_p.id]


def test_seeded_demo_players_are_untouched(session):
    db = session
    comm = player_service.get_or_create_default_community(db)
    p, cp = _player(db, comm.id, "76561190000000003", seeded=True)
    db.add(PlayerMatchRecord(player_id=p.id, provider="leetify", external_match_id="demo"))
    db.commit()
    leetify_retention.enforce_leetify_retention(db)
    db.refresh(cp)
    assert cp.leetify_rating == 3.1


def test_old_generation_snapshots_are_scrubbed(session):
    db = session
    comm = player_service.get_or_create_default_community(db)
    room = MatchRoom(community_id=comm.id, title="Old room", status="FINALIZED", share_slug="old-room")
    db.add(room)
    db.flush()
    gen = TeamGeneration(
        room_id=room.id,
        proposal_number=1,
        action_type="GENERATE",
        algorithm_version="x",
        normalizer_version="x",
        map_pool_version="x",
        seed=1,
        partition_key="k",
        team_a_ids_json="[]",
        team_b_ids_json="[]",
        team_a_strength=1.0,
        team_b_strength=1.0,
        strength_diff=0.0,
        objective_score=0.0,
        input_snapshot_json=json.dumps([{"id": "a", "leetify_rating": 2.0, "aim_rating": 70, "faceit_elo": 2000}]),
        constraints_snapshot_json="{}",
        objective_components_json="{}",
        explanation_json="{}",
        alternatives_json="[]",
        created_at=(datetime.now(timezone.utc) - timedelta(hours=10)).replace(tzinfo=None),
    )
    db.add(gen)
    db.commit()
    assert leetify_retention.enforce_leetify_retention(db)["generations_scrubbed"] == 1
    db.refresh(gen)
    item = json.loads(gen.input_snapshot_json)[0]
    assert item["leetify_rating"] is None and item["aim_rating"] is None
    assert item["faceit_elo"] == 2000


def test_balancer_flag_and_strip_inputs():
    with patch.dict(os.environ, {"STACKFORGE_LEETIFY_IN_BALANCER": "0"}):
        assert leetify_retention.leetify_in_balancer_enabled() is False
    with patch.dict(os.environ, {"STACKFORGE_LEETIFY_IN_BALANCER": "1"}):
        assert leetify_retention.leetify_in_balancer_enabled() is True
    pin = PlayerInput(
        community_player_id="c1",
        display_name="A",
        steam_id64=None,
        identity_status="MANUAL_ONLY",
        leetify_rating=4.0,
        aim_rating=80.0,
        premier_rating=20000,
        premier_source="leetify_public_api",
        faceit_elo=2100,
    )
    stripped, eff = strip_leetify_inputs(pin, {"aim_rating": 80.0, "adr": 85.0})
    assert stripped.leetify_rating is None and stripped.aim_rating is None and stripped.premier_rating is None
    assert stripped.faceit_elo == 2100
    assert eff == {"aim_rating": None, "adr": 85.0}
