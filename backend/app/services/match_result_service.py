from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AuditEvent,
    CommunityPlayer,
    FinalizedLineup,
    MatchResult,
    MatchRoom,
    TeamGeneration,
)
from app.schemas import MatchResultCreate, MatchResultOut

# Active-duty CS2 map names strictly for post-match recording (never for pre-match picking/veto)
VALID_CS2_MAPS = (
    "de_mirage",
    "de_inferno",
    "de_nuke",
    "de_overpass",
    "de_ancient",
    "de_anubis",
    "de_cache",
    "de_dust2",
    "de_train",
    "de_vertigo",
)


def to_match_result_out(res: MatchResult) -> MatchResultOut:
    return MatchResultOut(
        id=res.id,
        room_id=res.room_id,
        generation_id=res.generation_id,
        share_slug=res.share_slug,
        map_played=res.map_played,
        team_a_score=res.team_a_score,
        team_b_score=res.team_b_score,
        winner_side=res.winner_side,
        external_match_url=res.external_match_url,
        demo_reference=res.demo_reference,
        result_source=res.result_source,
        validation_status=res.validation_status,
        model_version=res.model_version,
        normalizer_version=res.normalizer_version,
        notes=res.notes,
        recorded_by=res.recorded_by,
        played_at=res.played_at,
        created_at=res.created_at,
    )


def mark_room_played(db: Session, community_id: str, room_id: str) -> MatchRoom:
    room = db.scalar(
        select(MatchRoom).where(MatchRoom.id == room_id, MatchRoom.community_id == community_id)
    )
    if not room:
        raise HTTPException(status_code=404, detail="Match room not found.")
    if room.status not in ("FINALIZED", "PLAYED"):
        raise HTTPException(status_code=409, detail="Finalize a 5v5 proposal before marking the match played.")
    room.status = "PLAYED"
    room.version += 1
    db.add(
        AuditEvent(
            community_id=community_id,
            room_id=room.id,
            event_type="MATCH_MARKED_PLAYED",
            payload_json=json.dumps({"generation_id": room.finalized_proposal_id}),
        )
    )
    db.commit()
    db.refresh(room)
    return room


def record_match_result(
    db: Session,
    community_id: str,
    room_id: str,
    payload: MatchResultCreate,
) -> MatchResultOut:
    """
    Records the post-match outcome of a finalized 5v5 match.
    - Preserves finalized Team A / Team B assignments & exact input snapshot.
    - Records which random map was played (never selects a map pre-match).
    - Never mutates external Premier CSR, FACEIT ELO, or Leetify Rating.
    """
    room = db.scalar(
        select(MatchRoom).where(MatchRoom.id == room_id, MatchRoom.community_id == community_id)
    )
    if not room:
        raise HTTPException(status_code=404, detail="Match room not found.")
    if room.status not in ("FINALIZED", "PLAYED", "RESULT_RECORDED", "ANALYZED"):
        raise HTTPException(
            status_code=409,
            detail="Only a finalized match room can record a post-match result.",
        )

    fin = db.scalar(select(FinalizedLineup).where(FinalizedLineup.room_id == room.id))
    if not fin:
        raise HTTPException(status_code=409, detail="Finalized lineup snapshot not found for this room.")

    prop = db.scalar(select(TeamGeneration).where(TeamGeneration.id == fin.generation_id))
    if not prop:
        raise HTTPException(status_code=409, detail="Finalized team generation record not found.")

    raw_map = payload.map_played.strip().lower()
    if not raw_map.startswith("de_"):
        raw_map = f"de_{raw_map}"
    if raw_map not in VALID_CS2_MAPS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported map '{payload.map_played}'. Expected one of: {', '.join(VALID_CS2_MAPS)}.",
        )

    if payload.team_a_score == 0 and payload.team_b_score == 0:
        raise HTTPException(
            status_code=422,
            detail="A completed match result cannot have a 0-0 score.",
        )

    if payload.team_a_score > payload.team_b_score:
        inferred_winner = "A"
    elif payload.team_b_score > payload.team_a_score:
        inferred_winner = "B"
    else:
        inferred_winner = "TIE"

    winner = payload.winner_side or inferred_winner
    if winner != inferred_winner and payload.winner_side is not None:
        # Enforce score-winner consistency unless explicitly overridden with matching score
        raise HTTPException(
            status_code=422,
            detail=f"Winner '{winner}' conflicts with score {payload.team_a_score}-{payload.team_b_score} ({inferred_winner}).",
        )

    now = datetime.now(timezone.utc)
    played_at = payload.played_at or now
    existing = db.scalar(select(MatchResult).where(MatchResult.room_id == room.id))

    from app.services.trust_service import sanitize_safe_http_url

    safe_ext_url = sanitize_safe_http_url(payload.external_match_url) if payload.external_match_url else None
    safe_demo_ref = payload.demo_reference.strip()[:300] if payload.demo_reference and payload.demo_reference.strip() else None

    if existing:
        if not payload.allow_moderator_correction:
            raise HTTPException(
                status_code=409,
                detail="Match result already recorded for this room. Enable moderator correction with a reason to revise it.",
            )
        if not (payload.correction_reason and payload.correction_reason.strip()):
            raise HTTPException(
                status_code=422,
                detail="Moderator result correction requires a non-empty correction_reason.",
            )
        existing.map_played = raw_map
        existing.team_a_score = payload.team_a_score
        existing.team_b_score = payload.team_b_score
        existing.winner_side = winner
        if payload.external_match_url is not None:
            existing.external_match_url = safe_ext_url
        if payload.demo_reference is not None:
            existing.demo_reference = safe_demo_ref
        existing.result_source = payload.result_source
        existing.validation_status = "CONFIRMED"
        existing.notes = payload.notes.strip() if payload.notes else None
        existing.recorded_by = payload.recorded_by.strip()
        existing.played_at = played_at
        res_row = existing
    else:
        res_row = MatchResult(
            room_id=room.id,
            community_id=community_id,
            generation_id=prop.id,
            share_slug=fin.share_slug,
            map_played=raw_map,
            team_a_score=payload.team_a_score,
            team_b_score=payload.team_b_score,
            winner_side=winner,
            external_match_url=safe_ext_url,
            demo_reference=safe_demo_ref,
            result_source=payload.result_source,
            validation_status="CONFIRMED",
            model_version=prop.algorithm_version,
            normalizer_version=prop.normalizer_version,
            lineup_snapshot_json=fin.lineup_snapshot_json,
            notes=payload.notes.strip() if payload.notes else None,
            recorded_by=payload.recorded_by.strip(),
            played_at=played_at,
        )
        db.add(res_row)

    room.status = "ANALYZED" if res_row.demo_reference else "RESULT_RECORDED"
    room.version += 1
    db.add(
        AuditEvent(
            community_id=community_id,
            room_id=room.id,
            event_type="MATCH_RESULT_CORRECTED" if existing else "MATCH_RESULT_RECORDED",
            actor=payload.recorded_by.strip(),
            payload_json=json.dumps(
                {
                    "map_played": raw_map,
                    "score": f"{payload.team_a_score}-{payload.team_b_score}",
                    "winner_side": winner,
                    "result_source": payload.result_source,
                    "correction_reason": payload.correction_reason.strip() if payload.correction_reason else None,
                }
            ),
        )
    )
    db.commit()
    db.refresh(res_row)
    return to_match_result_out(res_row)


def void_match_result(db: Session, community_id: str, room_id: str, reason: str, actor: str = "Moderator") -> MatchResultOut:
    clean_reason = reason.strip()
    if len(clean_reason) < 3:
        raise HTTPException(status_code=422, detail="Provide a valid reason (min 3 characters) to void a match result.")
    res = db.scalar(select(MatchResult).where(MatchResult.room_id == room_id, MatchResult.community_id == community_id))
    if not res:
        raise HTTPException(status_code=404, detail="Match result not found for this room.")
    if res.validation_status == "VOIDED":
        raise HTTPException(status_code=409, detail="Match result is already voided.")
    room = db.scalar(select(MatchRoom).where(MatchRoom.id == room_id, MatchRoom.community_id == community_id))
    res.validation_status = "VOIDED"
    if room and room.status in ("RESULT_RECORDED", "ANALYZED", "PLAYED"):
        room.status = "FINALIZED"
        room.version += 1
    db.add(
        AuditEvent(
            community_id=community_id,
            room_id=room_id,
            event_type="MATCH_RESULT_VOIDED",
            actor=actor.strip()[:120],
            payload_json=json.dumps({"result_id": res.id, "reason": clean_reason[:300]}),
        )
    )
    db.commit()
    db.refresh(res)
    return to_match_result_out(res)


def record_moderator_elo_adjustment(
    db: Session,
    community_id: str,
    community_player_id: str,
    delta: float,
    reason: str,
    actor: str = "Moderator",
) -> dict:
    if delta == 0 or not (-200.0 <= delta <= 200.0):
        raise HTTPException(status_code=422, detail="Elo adjustment delta must be non-zero within [-200, +200].")
    clean_reason = reason.strip()
    if len(clean_reason) < 3:
        raise HTTPException(status_code=422, detail="Moderator Elo adjustment requires a reason (min 3 characters).")
    cp = db.scalar(
        select(CommunityPlayer).where(
            CommunityPlayer.id == community_player_id,
            CommunityPlayer.community_id == community_id,
            CommunityPlayer.is_active.is_(True),
        )
    )
    if not cp:
        raise HTTPException(status_code=404, detail="Community player not found.")
    ev = AuditEvent(
        community_id=community_id,
        room_id=None,
        event_type="COMMUNITY_ELO_ADJUSTMENT",
        actor=actor.strip()[:120],
        payload_json=json.dumps(
            {
                "community_player_id": cp.id,
                "display_name": cp.display_name,
                "delta": round(float(delta), 1),
                "reason": clean_reason[:300],
            }
        ),
    )
    db.add(ev)
    db.commit()
    return {
        "ok": True,
        "community_player_id": cp.id,
        "display_name": cp.display_name,
        "delta": round(float(delta), 1),
        "reason": clean_reason,
    }


def _compute_mvp_from_stats(player_stats: list[dict]) -> dict | None:
    if not player_stats:
        return None

    def _impact(entry: dict) -> tuple[float, int, float]:
        kills = int(entry.get("kills") or 0)
        deaths = int(entry.get("deaths") or 0)
        assists = int(entry.get("assists") or 0)
        adr = float(entry.get("adr") or 0.0)
        clutches = int(entry.get("clutch_wins") or 0)
        multi = int(entry.get("multi_kills") or 0)
        score = round(kills * 1.0 + assists * 0.45 + adr * 0.08 - deaths * 0.45 + clutches * 1.2 + multi * 0.35, 2)
        return (score, kills, adr)

    best = max(player_stats, key=_impact)
    score, _, _ = _impact(best)
    return {
        "community_player_id": best.get("community_player_id"),
        "display_name": best.get("display_name"),
        "team": best.get("team"),
        "kills": best.get("kills"),
        "deaths": best.get("deaths"),
        "assists": best.get("assists"),
        "adr": best.get("adr"),
        "impact_score": score,
        "rationale": (
            f"{best.get('kills', 0)}-{best.get('deaths', 0)}-{best.get('assists', 0)}"
            + (f" • {float(best['adr']):.1f} ADR" if best.get("adr") is not None else "")
            + f" (impact {score:.1f})"
        ),
    }


def record_match_player_stats(
    db: Session,
    community_id: str,
    room_id: str,
    entries: list[dict],
    actor: str = "Host",
    source: str = "manual_scoreboard",
) -> dict:
    res = db.scalar(select(MatchResult).where(MatchResult.room_id == room_id, MatchResult.community_id == community_id))
    if not res:
        raise HTTPException(status_code=404, detail="Record a match result before submitting player scoreboard stats.")
    if res.validation_status == "VOIDED":
        raise HTTPException(status_code=409, detail="Cannot record scoreboard stats for a VOIDED match result.")
    snap = json.loads(res.lineup_snapshot_json)
    side_by_id: dict[str, tuple[str, str]] = {}
    for side_key, side_label in (("team_a", "A"), ("team_b", "B")):
        for m in snap.get(side_key, []):
            if isinstance(m, dict) and m.get("id"):
                side_by_id[m["id"]] = (side_label, m.get("display_name", m["id"]))

    cleaned_entries: list[dict] = []
    seen_ids: set[str] = set()
    for item in entries:
        cid = item.get("community_player_id")
        if not cid or cid not in side_by_id or cid in seen_ids:
            raise HTTPException(status_code=422, detail=f"Invalid or duplicate lineup player '{cid}' in scoreboard stats.")
        seen_ids.add(cid)
        team_label, disp_name = side_by_id[cid]
        cleaned_entries.append(
            {
                "community_player_id": cid,
                "display_name": disp_name,
                "team": team_label,
                "kills": int(item.get("kills", 0)),
                "deaths": int(item.get("deaths", 0)),
                "assists": int(item.get("assists", 0)),
                "adr": round(float(item["adr"]), 1) if item.get("adr") is not None else None,
                "hs_pct": round(float(item["hs_pct"]), 1) if item.get("hs_pct") is not None else None,
                "clutch_wins": int(item.get("clutch_wins") or 0),
                "multi_kills": int(item.get("multi_kills") or 0),
            }
        )

    mvp = _compute_mvp_from_stats(cleaned_entries)
    db.add(
        AuditEvent(
            community_id=community_id,
            room_id=room_id,
            event_type="MATCH_PLAYER_STATS",
            actor=actor.strip()[:120],
            payload_json=json.dumps(
                {
                    "result_id": res.id,
                    "source": source,
                    "player_stats": cleaned_entries,
                    "mvp": mvp,
                }
            ),
        )
    )
    db.commit()
    return {"room_id": room_id, "result_id": res.id, "mvp": mvp, "player_stats": cleaned_entries}


def _k_factor_for_matches(matches_played: int) -> float:
    if matches_played < 5:
        return 32.0
    if matches_played < 15:
        return 24.0
    return 18.0


def _elo_confidence(matches_played: int) -> tuple[float, float, str]:
    conf = round(min(0.98, matches_played / 12.0), 2)
    uncertainty = round(max(25.0, 200.0 / (1.0 + matches_played * 0.35)), 1)
    tier = "PROVISIONAL" if matches_played < 3 else ("CALIBRATING" if matches_played < 8 else "ESTABLISHED")
    return conf, uncertainty, tier


def get_community_standings(db: Session, community_id: str, *, viewer_is_admin: bool = True) -> dict:
    """
    Aggregates private 5v5 match outcomes into a separate Community Elo leaderboard.
    Never modifies or overwrites external Valve Premier CSR, FACEIT ELO, or Leetify Rating.
    """
    all_results = db.scalars(
        select(MatchResult)
        .where(MatchResult.community_id == community_id)
        .order_by(MatchResult.played_at.asc(), MatchResult.created_at.asc())
    ).all()
    results = [r for r in all_results if r.validation_status != "VOIDED"]

    audit_rows = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.community_id == community_id,
            AuditEvent.event_type.in_(("COMMUNITY_ELO_ADJUSTMENT", "MATCH_PLAYER_STATS")),
        )
        .order_by(AuditEvent.created_at.asc())
    ).all()

    elo_adjustments: list[tuple[datetime, dict]] = []
    stats_by_room_id: dict[str, dict] = {}
    for ev in audit_rows:
        try:
            payload = json.loads(ev.payload_json)
        except json.JSONDecodeError:
            continue
        if ev.event_type == "COMMUNITY_ELO_ADJUSTMENT":
            ts = ev.created_at if ev.created_at.tzinfo is not None else ev.created_at.replace(tzinfo=timezone.utc)
            elo_adjustments.append((ts, payload))
        elif ev.event_type == "MATCH_PLAYER_STATS" and ev.room_id:
            stats_by_room_id[ev.room_id] = payload

    cps = db.scalars(
        select(CommunityPlayer)
        .options(joinedload(CommunityPlayer.player))
        .where(CommunityPlayer.community_id == community_id)
    ).all()
    cp_map = {cp.id: cp for cp in cps}

    stats: dict[str, dict] = {}
    recent_matches: list[dict] = []

    def _slot(pid: str, display_name: str, steam_id64: str | None) -> dict:
        if pid not in stats:
            cp = cp_map.get(pid)
            # Fail CLOSED for missing/purged or archived PRIVATE profiles.
            hide_private = (not viewer_is_admin) and (cp is None or cp.player.profile_visibility == "PRIVATE")
            stats[pid] = {
                "community_player_id": pid,
                "display_name": cp.display_name if cp else display_name,
                "steam_id64": None if hide_private else (cp.player.steam_id64 if cp else steam_id64),
                "avatar_url": None if hide_private else (cp.player.avatar_url if cp else None),
                "matches": 0,
                "wins": 0,
                "losses": 0,
                "ties": 0,
                "rounds_won": 0,
                "rounds_lost": 0,
                "community_internal_rating": 1000.0,
                "peak_elo": 1000.0,
                "last_elo_delta": 0.0,
                "mvp_count": 0,
                "streak": 0,
                "last_map": None,
                "last_played_at": None,
            }
        return stats[pid]

    adj_idx = 0

    def _apply_adjustments_until(cutoff: datetime) -> None:
        nonlocal adj_idx
        while adj_idx < len(elo_adjustments) and elo_adjustments[adj_idx][0] <= cutoff:
            _, pld = elo_adjustments[adj_idx]
            pid = pld.get("community_player_id")
            delta = float(pld.get("delta") or 0.0)
            if pid:
                rec = _slot(pid, pld.get("display_name", pid), None)
                rec["community_internal_rating"] = round(rec["community_internal_rating"] + delta, 1)
                rec["peak_elo"] = max(rec["peak_elo"], rec["community_internal_rating"])
                rec["last_elo_delta"] = round(delta, 1)
            adj_idx += 1

    for r in results:
        r_ts = r.played_at if r.played_at.tzinfo is not None else r.played_at.replace(tzinfo=timezone.utc)
        _apply_adjustments_until(r_ts)

        snap = json.loads(r.lineup_snapshot_json)
        team_a = snap.get("team_a", [])
        team_b = snap.get("team_b", [])

        for m in team_a + team_b:
            _slot(m["id"], m.get("display_name", m["id"]), m.get("steam_id64"))

        avg_a = (
            sum(stats[m["id"]]["community_internal_rating"] for m in team_a) / len(team_a)
            if team_a
            else 1000.0
        )
        avg_b = (
            sum(stats[m["id"]]["community_internal_rating"] for m in team_b) / len(team_b)
            if team_b
            else 1000.0
        )
        exp_a = 1.0 / (1.0 + 10.0 ** ((avg_b - avg_a) / 400.0))
        exp_b = 1.0 - exp_a
        mov = 1.0 if r.winner_side == "TIE" else min(1.35, 1.0 + abs(r.team_a_score - r.team_b_score) / 26.0)

        match_deltas: dict[str, float] = {}
        for side, members, rf, ra, exp_side in (
            ("A", team_a, r.team_a_score, r.team_b_score, exp_a),
            ("B", team_b, r.team_b_score, r.team_a_score, exp_b),
        ):
            actual = 0.5 if r.winner_side == "TIE" else (1.0 if r.winner_side == side else 0.0)
            for m in members:
                rec = stats[m["id"]]
                k_val = _k_factor_for_matches(rec["matches"])
                delta = round(k_val * mov * (actual - exp_side), 1)
                rec["matches"] += 1
                rec["rounds_won"] += rf
                rec["rounds_lost"] += ra
                rec["last_map"] = r.map_played
                rec["last_played_at"] = r.played_at.isoformat()
                rec["community_internal_rating"] = round(rec["community_internal_rating"] + delta, 1)
                rec["peak_elo"] = max(rec["peak_elo"], rec["community_internal_rating"])
                rec["last_elo_delta"] = delta
                match_deltas[m["id"]] = delta
                if r.winner_side == "TIE":
                    rec["ties"] += 1
                    rec["streak"] = 0
                elif r.winner_side == side:
                    rec["wins"] += 1
                    rec["streak"] = rec["streak"] + 1 if rec["streak"] >= 0 else 1
                else:
                    rec["losses"] += 1
                    rec["streak"] = rec["streak"] - 1 if rec["streak"] <= 0 else -1

        pstats_bundle = stats_by_room_id.get(r.room_id) or {}
        mvp = pstats_bundle.get("mvp")
        if mvp and mvp.get("community_player_id") in stats:
            stats[mvp["community_player_id"]]["mvp_count"] += 1

        def _is_hidden_player(pid: str) -> bool:
            if viewer_is_admin:
                return False
            cp = cp_map.get(pid)
            return cp is None or cp.player.profile_visibility == "PRIVATE" or cp.stats_visibility == "HOST_ONLY"

        def _redact_team(members: list[dict], deltas: dict[str, float] = match_deltas) -> list[dict]:
            out = []
            for m in members:
                mid = m.get("id", "")
                cp = cp_map.get(mid)
                hide_priv = (not viewer_is_admin) and (cp is None or cp.player.profile_visibility == "PRIVATE")
                hide_stats = hide_priv or ((not viewer_is_admin) and cp is not None and cp.stats_visibility == "HOST_ONLY")
                out.append(
                    {
                        "id": m.get("id"),
                        "display_name": m.get("display_name"),
                        "steam_id64": None if hide_priv else m.get("steam_id64"),
                        "primary_role": m.get("primary_role"),
                        "elo_delta": None if hide_stats else deltas.get(mid, 0.0),
                    }
                )
            return out

        safe_mvp = mvp
        if mvp and _is_hidden_player(mvp.get("community_player_id", "")):
            safe_mvp = {
                "community_player_id": mvp.get("community_player_id"),
                "display_name": mvp.get("display_name"),
                "rationale": "Scoreboard details restricted to hosts/admins.",
            }
        safe_summaries = [
            s
            for s in pstats_bundle.get("player_stats", [])
            if not _is_hidden_player(s.get("community_player_id", ""))
        ]

        recent_matches.append(
            {
                "id": r.id,
                "room_id": r.room_id,
                "share_slug": r.share_slug,
                "map_played": r.map_played,
                "team_a_score": r.team_a_score,
                "team_b_score": r.team_b_score,
                "winner_side": r.winner_side,
                "result_source": r.result_source,
                "validation_status": r.validation_status,
                "played_at": r.played_at.isoformat(),
                "team_a": _redact_team(team_a),
                "team_b": _redact_team(team_b),
                "mvp": safe_mvp,
                "player_summaries": safe_summaries,
            }
        )

    _apply_adjustments_until(datetime.max.replace(tzinfo=timezone.utc))

    standings = []
    for rec in stats.values():
        m = rec["matches"]
        conf, uncertainty, tier = _elo_confidence(m)
        rec["win_pct"] = round((rec["wins"] / m) * 100.0, 1) if m > 0 else 0.0
        rec["round_diff"] = rec["rounds_won"] - rec["rounds_lost"]
        rec["elo_confidence"] = conf
        rec["elo_uncertainty"] = uncertainty
        rec["elo_tier"] = tier
        standings.append(rec)

    standings.sort(
        key=lambda x: (-x["community_internal_rating"], -x["wins"], -x["round_diff"], x["display_name"])
    )
    return {
        "total_matches_recorded": len(results),
        "separation_note": "Community Elo & match standings track private 5v5 rooms only and never alter Valve Premier, FACEIT, or Leetify ratings.",
        "standings": standings,
        "recent_matches": list(reversed(recent_matches[-15:])),
    }


def get_community_matches(db: Session, community_id: str, *, viewer_is_admin: bool = True) -> dict:
    standings_data = get_community_standings(db, community_id, viewer_is_admin=viewer_is_admin)
    return {
        "total_matches_recorded": standings_data["total_matches_recorded"],
        "matches": standings_data["recent_matches"],
    }
