from __future__ import annotations

import json
import statistics
from collections import defaultdict
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import CommunityPlayer, MatchResult, PlayerMatchRecord

ACTIVE_DUTY_MAPS = (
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


def canonical_map_name(raw_map: str | None) -> str | None:
    if not raw_map or not raw_map.strip():
        return None
    cleaned = raw_map.strip().lower()
    if not cleaned.startswith("de_") and cleaned in {m[3:] for m in ACTIVE_DUTY_MAPS}:
        return f"de_{cleaned}"
    return cleaned


def _confidence_tier(sample_count: int) -> str:
    if sample_count < 3:
        return "INSUFFICIENT"
    if sample_count < 6:
        return "LOW"
    if sample_count < 12:
        return "MEDIUM"
    return "HIGH"


def compute_player_map_intelligence(
    db: Session,
    community_id: str,
    community_player_id: str,
    *,
    viewer_is_admin: bool = True,
) -> dict[str, Any]:
    """
    Aggregates per-map CS2 performance from external match records, community 5v5 results,
    and provider map deltas without forcing map selection or drawing conclusions from tiny samples.
    """
    cp = db.scalar(
        select(CommunityPlayer)
        .options(joinedload(CommunityPlayer.player))
        .where(
            CommunityPlayer.id == community_player_id,
            CommunityPlayer.community_id == community_id,
            CommunityPlayer.is_active.is_(True),
        )
    )
    if not cp:
        raise HTTPException(status_code=404, detail="Player not found in community.")
    if not viewer_is_admin and cp.player.profile_visibility == "PRIVATE":
        raise HTTPException(status_code=403, detail="This player's profile is restricted to hosts and admins.")

    host_only = (not viewer_is_admin) and (cp.stats_visibility == "HOST_ONLY")
    if host_only:
        return {
            "community_player_id": cp.id,
            "display_name": cp.display_name,
            "restricted": True,
            "map_policy_note": "Maps remain random in match generation; map intelligence is restricted to hosts/admins.",
            "maps": [],
            "progression": [],
        }

    provider_deltas: dict[str, float] = {}
    if cp.map_ratings_json:
        try:
            raw_deltas = json.loads(cp.map_ratings_json)
            for k, v in raw_deltas.items():
                cname = canonical_map_name(k)
                if cname and isinstance(v, (int, float)):
                    provider_deltas[cname] = float(v)
        except json.JSONDecodeError:
            provider_deltas = {}

    buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "matches": 0,
            "wins": 0,
            "losses": 0,
            "ties": 0,
            "adrs": [],
            "kds": [],
            "hss": [],
            "leetify_ratings": [],
            "sources": set(),
        }
    )

    ext_records = db.scalars(
        select(PlayerMatchRecord)
        .where(PlayerMatchRecord.player_id == cp.player_id)
        .order_by(PlayerMatchRecord.played_at.asc())
    ).all()

    progression: list[dict[str, Any]] = []
    for rec in ext_records:
        cname = canonical_map_name(rec.map_name)
        if cname:
            b = buckets[cname]
            b["matches"] += 1
            if rec.outcome == "win":
                b["wins"] += 1
            elif rec.outcome == "loss":
                b["losses"] += 1
            elif rec.outcome == "tie":
                b["ties"] += 1
            if rec.adr is not None:
                b["adrs"].append(rec.adr)
            if rec.kd_ratio is not None:
                b["kds"].append(rec.kd_ratio)
            if rec.hs_pct is not None:
                b["hss"].append(rec.hs_pct)
            if rec.leetify_rating is not None:
                b["leetify_ratings"].append(rec.leetify_rating)
            b["sources"].add(rec.provider)

        progression.append(
            {
                "source": rec.provider,
                "map_name": cname or rec.map_name,
                "outcome": rec.outcome,
                "score_text": rec.score_text,
                "adr": rec.adr,
                "kd_ratio": rec.kd_ratio,
                "hs_pct": rec.hs_pct,
                "leetify_rating": rec.leetify_rating,
                "played_at": rec.played_at.isoformat(),
            }
        )

    comm_results = db.scalars(
        select(MatchResult)
        .where(
            MatchResult.community_id == community_id,
            MatchResult.validation_status != "VOIDED",
        )
        .order_by(MatchResult.played_at.asc(), MatchResult.created_at.asc())
    ).all()

    for mr in comm_results:
        snap = json.loads(mr.lineup_snapshot_json)
        in_a = any(m.get("id") == cp.id for m in snap.get("team_a", []))
        in_b = any(m.get("id") == cp.id for m in snap.get("team_b", []))
        if not in_a and not in_b:
            continue
        cname = canonical_map_name(mr.map_played)
        if not cname:
            continue
        side = "A" if in_a else "B"
        outcome = "tie" if mr.winner_side == "TIE" else ("win" if mr.winner_side == side else "loss")
        b = buckets[cname]
        b["matches"] += 1
        if outcome == "win":
            b["wins"] += 1
        elif outcome == "loss":
            b["losses"] += 1
        else:
            b["ties"] += 1
        b["sources"].add("community_match")
        progression.append(
            {
                "source": "community_match",
                "map_name": cname,
                "outcome": outcome,
                "score_text": f"{mr.team_a_score}-{mr.team_b_score}",
                "adr": None,
                "kd_ratio": None,
                "hs_pct": None,
                "leetify_rating": None,
                "played_at": mr.played_at.isoformat(),
            }
        )

    for mname in provider_deltas:
        if mname not in buckets:
            buckets[mname]["sources"].add("leetify_delta")

    map_rows: list[dict[str, Any]] = []
    for mname, b in buckets.items():
        n = b["matches"]
        decisive = b["wins"] + b["losses"]
        win_rate = round((b["wins"] / decisive) * 100.0, 1) if (n >= 3 and decisive > 0) else None
        avg_adr = round(sum(b["adrs"]) / len(b["adrs"]), 1) if b["adrs"] else None
        avg_kd = round(sum(b["kds"]) / len(b["kds"]), 2) if b["kds"] else None
        avg_hs = round(sum(b["hss"]) / len(b["hss"]), 1) if b["hss"] else None
        avg_lr = round(sum(b["leetify_ratings"]) / len(b["leetify_ratings"]), 3) if b["leetify_ratings"] else None

        raw_delta = provider_deltas.get(mname)
        if raw_delta is None and win_rate is not None:
            raw_delta = max(-10.0, min(10.0, (win_rate - 50.0) * 0.2))
        shrunk_delta = (
            round((n / (n + 6.0)) * float(raw_delta), 2)
            if (raw_delta is not None and n >= 3)
            else 0.0
        )

        conf = round(min(0.95, n / 15.0), 2)
        tier = _confidence_tier(n)
        map_rows.append(
            {
                "map_name": mname,
                "matches": n,
                "wins": b["wins"],
                "losses": b["losses"],
                "ties": b["ties"],
                "win_rate": win_rate,
                "avg_adr": avg_adr,
                "avg_kd": avg_kd,
                "avg_hs_pct": avg_hs,
                "avg_leetify_rating": avg_lr,
                "map_delta": shrunk_delta,
                "confidence": conf,
                "confidence_tier": tier,
                "sample_note": (
                    "Small sample (<3 matches); win rate withheld to avoid overfitting."
                    if n < 3
                    else f"Based on {n} tracked map match(es)."
                ),
                "sources": sorted(b["sources"]),
            }
        )

    map_rows.sort(key=lambda r: (-r["matches"], -(r["win_rate"] or -1.0), r["map_name"]))
    progression.sort(key=lambda r: r["played_at"], reverse=True)

    return {
        "community_player_id": cp.id,
        "display_name": cp.display_name,
        "restricted": False,
        "map_policy_note": "Maps remain random in match generation; map statistics inform internal robustness only when sample >= 3.",
        "maps": map_rows,
        "progression": progression[:30],
    }


def compute_community_chemistry(
    db: Session,
    community_id: str,
    *,
    player_id_filter: str | None = None,
    viewer_is_admin: bool = True,
) -> dict[str, Any]:
    """
    Computes observed teammate chemistry strictly from historical community 5v5 MatchResult rows.
    Never infers chemistry from usernames or assumptions, and gates scores on sample size >= 3.
    """
    results = db.scalars(
        select(MatchResult)
        .where(
            MatchResult.community_id == community_id,
            MatchResult.validation_status != "VOIDED",
        )
        .order_by(MatchResult.played_at.asc(), MatchResult.created_at.asc())
    ).all()

    cps = db.scalars(
        select(CommunityPlayer)
        .options(joinedload(CommunityPlayer.player))
        .where(CommunityPlayer.community_id == community_id)
    ).all()
    name_by_id = {cp.id: cp.display_name for cp in cps}
    hidden_ids: set[str] = set()
    if not viewer_is_admin:
        for cp in cps:
            if cp.player.profile_visibility == "PRIVATE" or cp.stats_visibility == "HOST_ONLY":
                hidden_ids.add(cp.id)

    pair_stats: dict[tuple[str, str], dict[str, Any]] = {}

    for mr in results:
        snap = json.loads(mr.lineup_snapshot_json)
        for side, members, rf, ra in (
            ("A", snap.get("team_a", []), mr.team_a_score, mr.team_b_score),
            ("B", snap.get("team_b", []), mr.team_b_score, mr.team_a_score),
        ):
            ids = [m["id"] for m in members if isinstance(m, dict) and m.get("id")]
            for m in members:
                if isinstance(m, dict) and m.get("id") and m["id"] not in name_by_id:
                    name_by_id[m["id"]] = m.get("display_name", m["id"])
            rd = rf - ra
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    a, b = sorted((ids[i], ids[j]))
                    if not viewer_is_admin and (a in hidden_ids or b in hidden_ids or a not in name_by_id or b not in name_by_id):
                        continue
                    if player_id_filter and player_id_filter not in (a, b):
                        continue
                    rec = pair_stats.setdefault(
                        (a, b),
                        {"matches": 0, "wins": 0, "losses": 0, "ties": 0, "round_diffs": []},
                    )
                    rec["matches"] += 1
                    rec["round_diffs"].append(rd)
                    if mr.winner_side == "TIE":
                        rec["ties"] += 1
                    elif mr.winner_side == side:
                        rec["wins"] += 1
                    else:
                        rec["losses"] += 1

    pairs_out: list[dict[str, Any]] = []
    for (a, b), rec in pair_stats.items():
        n = rec["matches"]
        decisive = rec["wins"] + rec["losses"]
        avg_rd = round(sum(rec["round_diffs"]) / n, 2)
        confidence = round(min(0.95, n / 10.0), 2)
        tier = (
            "INSUFFICIENT"
            if n < 3
            else ("LOW" if n < 5 else ("MEDIUM" if n < 8 else "HIGH"))
        )

        if n >= 3:
            raw_wr = round((rec["wins"] / decisive) * 100.0, 1) if decisive > 0 else 50.0
            # Laplace/Bayesian shrinkage toward 50% (prior weight 6 matches) prevents 3-0 overfitting
            shrunk_prob = (rec["wins"] + 0.5 * rec["ties"] + 3.0) / (n + 6.0)
            rd_bonus = max(-8.0, min(8.0, avg_rd * 0.6))
            chem_score = round(max(0.0, min(100.0, 50.0 + (shrunk_prob - 0.5) * 100.0 + rd_bonus)), 1)
            sd = statistics.pstdev(rec["round_diffs"])
            consistency = round(max(0.0, 1.0 - (sd / 13.0)), 2)
            insight = (
                f"{rec['wins']}-{rec['losses']}"
                + (f"-{rec['ties']}" if rec["ties"] else "")
                + f" together across {n} matches ({avg_rd:+.1f} avg round diff, {tier.title()} confidence)."
            )
        else:
            raw_wr = None
            chem_score = None
            consistency = None
            insight = f"Only {n} shared match(es) recorded — minimum 3 needed for reliable chemistry."

        pairs_out.append(
            {
                "player_a_id": a,
                "player_a_name": name_by_id.get(a, a),
                "player_b_id": b,
                "player_b_name": name_by_id.get(b, b),
                "shared_matches": n,
                "wins": rec["wins"],
                "losses": rec["losses"],
                "ties": rec["ties"],
                "win_rate": raw_wr,
                "avg_round_diff": avg_rd,
                "consistency": consistency,
                "chemistry_score": chem_score,
                "confidence": confidence,
                "confidence_tier": tier,
                "insight": insight,
            }
        )

    pairs_out.sort(
        key=lambda x: (
            0 if x["chemistry_score"] is not None else 1,
            -(x["chemistry_score"] if x["chemistry_score"] is not None else -1.0),
            -x["shared_matches"],
            x["player_a_name"],
        )
    )
    return {
        "total_matches_analyzed": len(results),
        "minimum_sample_threshold": 3,
        "pairs": pairs_out,
    }
