"""Player growth module: diagnose -> plan -> practise -> test in the next StackForge matches.

Everything here is deterministic and grounded in the player's own parsed demos:

- **Findings** are phrased "you: X of N (Y%) vs community Z%". They only appear once the sample
  gate is met (enough rounds/events), so a single bad night never becomes a "weakness".
- **Priority** combines how far below the community baseline a metric is with how strongly that
  metric tracks winning. Research on pro CS2 shows damage/kill-differential metrics track round
  wins far more closely (r ~ 0.95) than utility (r ~ 0.37) or flash assists (r ~ 0.25), so those
  are weighted lower for diagnosis even though they stay useful coaching cues.
- **Plans** have one focus, a small daily minute cap, free drills, a *process* goal for matches
  (something you control, e.g. "peek only when a teammate can trade") and a measurable target
  for the next few StackForge matches.
- **Progress** compares the focus metric in demos played after the plan started with the baseline
  the plan recorded, and shows your own trend over time. Comparison is mainly against your past
  self; there is deliberately no public leaderboard of weaknesses.

Aim-trainer scores are not used as progress evidence: research finds they measure aim reliably
but transfer to match performance is unproven, so only match stats count.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Commendation, CommunityPlayer, DemoPlayerStat, DemoUpload, GrowthPlan
from app.services.outcome_rating import player_history

WINDOW_DEMOS = 10
MIN_ROUNDS = 40  # sample gate for any finding (~2 full matches)
PLAN_TARGET_MATCHES = 3
COMMENDATION_TAGS = ("great_comms", "clutch_player", "utility_master", "team_player", "calm_leader", "entry_fragger")


@dataclass(frozen=True)
class Drill:
    name: str
    minutes: int
    how: str
    where: str


@dataclass(frozen=True)
class MetricSpec:
    key: str
    label: str
    higher_is_better: bool
    weight: float  # how strongly this tracks winning (diagnosis priority)
    min_events: int
    unit: str
    focus_title: str
    process_goal: str
    review_checklist: tuple[str, ...]
    drills: tuple[Drill, ...]


DRILLS_TRADE = (
    Drill("Trade-spacing review", 10, "Watch your last demo's deaths only; note where your nearest teammate was.", "CS2 demo viewer (Shift+F2)"),
    Drill("Prefire lanes", 10, "Run one map's prefire route twice; stop at each angle as if a teammate is entry-fragging.", "Workshop: CSStats / Yprac prefire maps"),
)
DRILLS_OPENING = (
    Drill("Counter-strafe + first bullet", 10, "Strafe, stop, tap. Only count hits fired while fully stopped.", "Workshop: aim_botz"),
    Drill("Off-angle holds", 10, "Practise 3 off-angles per site on your weakest map; hold, don't peek.", "Offline server with bots"),
)
DRILLS_DAMAGE = (
    Drill("Crosshair placement walk", 10, "Walk common routes keeping the crosshair at head height on every corner.", "Offline server, any active-duty map"),
    Drill("Spray transfer", 10, "AK/M4 first 10 bullets onto 2 bots, then transfer.", "Workshop: Recoil Master / aim_botz"),
)
DRILLS_UTILITY = (
    Drill("Five lineups", 15, "Learn 5 smokes/flashes/mollies for one site on your most played map; throw each 5 times.", "Offline server + Yprac utility maps"),
    Drill("Pop-flash for a teammate", 10, "Practise flashes that blind the angle your entry will peek, not yourself.", "Offline server"),
)
DRILLS_CLUTCH = (
    Drill("1vX retakes", 15, "Retake servers or bots: play time, isolate duels, use sound.", "Community retake servers"),
)
DRILLS_SURVIVAL = (
    Drill("Death audit", 10, "For each death in your last demo: was it needed? tag it 'trade', 'info' or 'wasted'.", "CS2 demo viewer"),
    Drill("Utility before contact", 10, "Never take a duel you could have flashed first; rehearse on 2 bot setups.", "Offline server"),
)

METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        "untraded_death_pct", "Untraded deaths", False, 1.0, 10, "%",
        "Die where a teammate can trade you",
        "Before any peek, check a teammate can trade within ~5 seconds; if not, wait or fall back.",
        ("Find your 3 untraded deaths with the longest distance to a teammate.", "For each: where should you have been?"),
        DRILLS_TRADE,
    ),
    MetricSpec(
        "opening_duel_win_pct", "Opening duel win rate", True, 0.9, 8, "%",
        "Win (or avoid) the first duel",
        "Take the first duel only with utility or a trade lined up; otherwise hold an off-angle.",
        ("List every opening death: was it a dry peek, a swing, or a flash?", "Pick one you could have avoided."),
        DRILLS_OPENING,
    ),
    MetricSpec(
        "adr", "ADR (damage per round)", True, 1.0, 0, "",
        "Do more damage every round",
        "Pre-aim common angles at head height and fire only when fully stopped.",
        ("Find 3 duels you lost at full HP: crosshair height? moving shots?",),
        DRILLS_DAMAGE,
    ),
    MetricSpec(
        "kast", "KAST", True, 0.85, 0, "%",
        "Contribute every round",
        "Each round, aim to do one of: get a kill, an assist, survive, or die tradeable.",
        ("Find rounds with no K, A, S or T: what were you doing?",),
        DRILLS_SURVIVAL,
    ),
    MetricSpec(
        "utility_damage_per_round", "Utility damage per round", True, 0.35, 0, "",
        "Make your grenades count",
        "Buy and throw your HE/molly before contact on at least half your rounds.",
        ("Count rounds where you died with unused utility.",),
        DRILLS_UTILITY,
    ),
    MetricSpec(
        "enemies_flashed_per_round", "Enemies flashed per round", True, 0.3, 0, "",
        "Flash for your team",
        "Call your flash and throw it for the teammate entering, not for yourself.",
        ("Find 3 flashes that blinded no one: what went wrong?",),
        DRILLS_UTILITY,
    ),
    MetricSpec(
        "clutch_win_pct", "Clutch win rate", True, 0.4, 5, "%",
        "Close out clutches",
        "In a 1vX, slow down, use the clock and fight one opponent at a time.",
        ("Rewatch each lost clutch: did you take two duels at once?",),
        DRILLS_CLUTCH,
    ),
)
METRICS_BY_KEY = {m.key: m for m in METRICS}


def _aggregate(rows: list[DemoPlayerStat]) -> dict:
    rounds = sum(r.rounds_played for r in rows)
    deaths = sum(r.deaths for r in rows)
    traded = sum(r.traded_deaths for r in rows)
    ok = sum(r.opening_kills for r in rows)
    od = sum(r.opening_deaths for r in rows)
    clutches = sum(r.clutches_played for r in rows)

    def wavg(attr: str) -> float | None:
        pairs = [(getattr(r, attr), r.rounds_played) for r in rows if getattr(r, attr) is not None and r.rounds_played]
        w = sum(x for _, x in pairs)
        return round(sum(v * x for v, x in pairs) / w, 2) if w else None

    return {
        "demos": len(rows),
        "rounds": rounds,
        "values": {
            "untraded_death_pct": round(100 * (deaths - traded) / deaths, 1) if deaths else None,
            "opening_duel_win_pct": round(100 * ok / (ok + od), 1) if (ok + od) else None,
            "adr": wavg("adr"),
            "kast": wavg("kast"),
            "utility_damage_per_round": round(sum(r.utility_damage for r in rows) / rounds, 2) if rounds else None,
            "enemies_flashed_per_round": round(sum(r.enemies_flashed for r in rows) / rounds, 2) if rounds else None,
            "clutch_win_pct": round(100 * sum(r.clutches_won for r in rows) / clutches, 1) if clutches else None,
        },
        "events": {
            "untraded_death_pct": (deaths - traded, deaths),
            "opening_duel_win_pct": (ok, ok + od),
            "clutch_win_pct": (sum(r.clutches_won for r in rows), clutches),
        },
    }


def _player_rows(db: Session, community_player_id: str, limit: int | None = WINDOW_DEMOS, since: datetime | None = None):
    q = (
        select(DemoPlayerStat, DemoUpload.created_at, DemoUpload.map_name, DemoUpload.id)
        .join(DemoUpload, DemoUpload.id == DemoPlayerStat.demo_id)
        .where(DemoPlayerStat.community_player_id == community_player_id, DemoUpload.status == "PARSED")
        .order_by(DemoUpload.created_at.desc())
    )
    if since is not None:
        q = q.where(DemoUpload.created_at >= since)
    if limit:
        q = q.limit(limit)
    return db.execute(q).all()


def _community_rows(db: Session, community_id: str, limit_demos: int = 30) -> list[DemoPlayerStat]:
    demo_ids = db.scalars(
        select(DemoUpload.id)
        .where(DemoUpload.community_id == community_id, DemoUpload.status == "PARSED")
        .order_by(DemoUpload.created_at.desc())
        .limit(limit_demos)
    ).all()
    if not demo_ids:
        return []
    return db.scalars(
        select(DemoPlayerStat).where(DemoPlayerStat.demo_id.in_(demo_ids), DemoPlayerStat.community_player_id.is_not(None))
    ).all()


def _gap(spec: MetricSpec, mine: float, base: float) -> float:
    """Relative shortfall vs baseline (positive = worse than community)."""
    if base == 0:
        return 0.0
    rel = (mine - base) / abs(base)
    return round(-rel if spec.higher_is_better else rel, 4)


def _sentence(spec: MetricSpec, mine: float, base: float, events: tuple[int, int] | None) -> str:
    unit = spec.unit
    if spec.key == "untraded_death_pct" and events:
        return f"You died untraded in {events[0]} of {events[1]} deaths ({mine:.0f}%) vs community {base:.0f}%."
    if spec.key == "opening_duel_win_pct" and events:
        return f"You won {events[0]} of {events[1]} opening duels ({mine:.0f}%) vs community {base:.0f}%."
    if spec.key == "clutch_win_pct" and events:
        return f"You won {events[0]} of {events[1]} clutches ({mine:.0f}%) vs community {base:.0f}%."
    return f"Your {spec.label} is {mine:g}{unit} vs community {base:g}{unit}."


def diagnose(db: Session, community_id: str, community_player_id: str) -> dict:
    rows = [r[0] for r in _player_rows(db, community_player_id)]
    mine = _aggregate(rows)
    community = _aggregate(_community_rows(db, community_id))
    gate_ok = mine["rounds"] >= MIN_ROUNDS

    findings: list[dict] = []
    strengths: list[dict] = []
    if gate_ok:
        for spec in METRICS:
            mv, bv = mine["values"].get(spec.key), community["values"].get(spec.key)
            if mv is None or bv is None:
                continue
            ev = mine["events"].get(spec.key)
            if spec.min_events and (ev is None or ev[1] < spec.min_events):
                continue
            gap = _gap(spec, mv, bv)
            item = {
                "key": spec.key,
                "label": spec.label,
                "value": mv,
                "community": bv,
                "events": list(ev) if ev else None,
                "gap": gap,
                "priority": round(gap * spec.weight, 4),
                "text": _sentence(spec, mv, bv, ev),
            }
            if gap >= 0.08:  # at least 8% worse than the community
                findings.append(item)
            elif gap <= -0.08:
                strengths.append(item)
    findings.sort(key=lambda f: f["priority"], reverse=True)
    strengths.sort(key=lambda f: f["gap"])
    return {
        "sample": {"demos": mine["demos"], "rounds": mine["rounds"], "min_rounds": MIN_ROUNDS, "gate_met": gate_ok},
        "values": mine["values"],
        "community": community["values"],
        "findings": findings,
        "strengths": strengths[:3],
    }


def trends(db: Session, community_player_id: str, limit: int = 20) -> list[dict]:
    out = []
    for row, created_at, map_name, demo_id in reversed(_player_rows(db, community_player_id, limit=limit)):
        agg = _aggregate([row])["values"]
        out.append({"demo_id": demo_id, "played_at": created_at, "map_name": map_name, **agg})
    return out


def _plan_payload(spec: MetricSpec, finding: dict) -> dict:
    baseline = finding["value"]
    community = finding["community"]
    # Target: close half the gap to the community baseline within the next few matches.
    target = round(baseline + (community - baseline) * 0.5, 1)
    return {
        "focus_key": spec.key,
        "title": spec.focus_title,
        "why": finding["text"],
        "process_goal": spec.process_goal,
        "measurable_target": {
            "metric": spec.label,
            "from": baseline,
            "to": target,
            "higher_is_better": spec.higher_is_better,
            "over_next_matches": PLAN_TARGET_MATCHES,
        },
        "daily_minutes_cap": 25,
        "sessions_per_week": 4,
        "drills": [d.__dict__ for d in spec.drills],
        "demo_review_checklist": list(spec.review_checklist),
        "success_rule": "Judge each session by whether you followed the plan, not by your rating that night.",
    }


def _can_manage(principal, cp: CommunityPlayer, community_role: str | None = None) -> bool:
    from app.services.auth_service import ADMIN_ROLES

    if getattr(principal, "is_local_dev_bypass", False):
        return True
    is_admin = community_role.upper() in ADMIN_ROLES if community_role else principal.is_admin
    if is_admin:
        return True
    return bool(principal.linked_steam_id64 and cp.player and principal.linked_steam_id64 == cp.player.steam_id64)


def _load_cp(db: Session, community_id: str, community_player_id: str) -> CommunityPlayer:
    cp = db.scalar(
        select(CommunityPlayer).where(CommunityPlayer.id == community_player_id, CommunityPlayer.community_id == community_id)
    )
    if not cp:
        raise HTTPException(status_code=404, detail="Player not found.")
    return cp


def create_plan(
    db: Session, community_id: str, community_player_id: str, principal, community_role: str | None = None
) -> dict:
    cp = _load_cp(db, community_id, community_player_id)
    if not _can_manage(principal, cp, community_role):
        raise HTTPException(status_code=403, detail="Only an admin or the player themself can create their plan.")
    diag = diagnose(db, community_id, community_player_id)
    if not diag["sample"]["gate_met"]:
        raise HTTPException(
            status_code=422,
            detail=f"Need at least {MIN_ROUNDS} rounds of parsed demos for this player "
            f"(have {diag['sample']['rounds']}). Upload more match demos first.",
        )
    if not diag["findings"]:
        raise HTTPException(status_code=422, detail="No clear weakness vs the community right now. Keep it up!")
    finding = diag["findings"][0]
    spec = METRICS_BY_KEY[finding["key"]]
    payload = _plan_payload(spec, finding)
    now = datetime.now(timezone.utc)
    for old in db.scalars(
        select(GrowthPlan).where(GrowthPlan.community_player_id == cp.id, GrowthPlan.status == "ACTIVE")
    ).all():
        old.status, old.closed_at = "REPLACED", now
    plan = GrowthPlan(
        community_id=community_id,
        community_player_id=cp.id,
        focus_key=spec.key,
        baseline_value=payload["measurable_target"]["from"],
        target_value=payload["measurable_target"]["to"],
        plan_json=json.dumps(payload),
        created_by=principal.username,
        created_at=now,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan_out(db, plan)


def plan_out(db: Session, plan: GrowthPlan) -> dict:
    spec = METRICS_BY_KEY.get(plan.focus_key)
    since = plan.created_at if plan.created_at.tzinfo else plan.created_at.replace(tzinfo=timezone.utc)
    if db.get_bind().dialect.name == "sqlite":
        since = since.replace(tzinfo=None)
    after_rows = [r[0] for r in _player_rows(db, plan.community_player_id, limit=None, since=since)]
    after = _aggregate(after_rows)
    current = after["values"].get(plan.focus_key) if after_rows else None
    progress = None
    if current is not None and plan.baseline_value is not None and plan.target_value is not None and spec:
        span = plan.target_value - plan.baseline_value
        moved = current - plan.baseline_value
        progress = round(max(-1.0, min(1.5, moved / span)) if span else 0.0, 2)
    return {
        "id": plan.id,
        "community_player_id": plan.community_player_id,
        "status": plan.status,
        "created_at": plan.created_at,
        "closed_at": plan.closed_at,
        "plan": json.loads(plan.plan_json),
        "matches_since_start": after["demos"],
        "current_value": current,
        "progress_to_target": progress,  # 0 = baseline, 1 = target reached
        "target_reached": bool(progress is not None and progress >= 1.0 and after["demos"] >= PLAN_TARGET_MATCHES),
    }


def close_plan(db: Session, community_id: str, plan_id: str, principal, community_role: str | None = None) -> dict:
    plan = db.scalar(select(GrowthPlan).where(GrowthPlan.id == plan_id, GrowthPlan.community_id == community_id))
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    cp = _load_cp(db, community_id, plan.community_player_id)
    if not _can_manage(principal, cp, community_role):
        raise HTTPException(status_code=403, detail="Only an admin or the player themself can close this plan.")
    plan.status, plan.closed_at = "COMPLETED", datetime.now(timezone.utc)
    db.commit()
    return plan_out(db, plan)


def commendation_summary(db: Session, community_player_id: str) -> list[dict]:
    rows = db.execute(
        select(Commendation.tag, func.count(Commendation.id))
        .where(Commendation.to_community_player_id == community_player_id)
        .group_by(Commendation.tag)
        .order_by(func.count(Commendation.id).desc())
    ).all()
    return [{"tag": tag, "count": int(n)} for tag, n in rows]


def add_commendation(db: Session, community_id: str, room_id: str, to_cp_id: str, tag: str, principal) -> dict:
    from app.models import MatchRoom, MatchRoomPlayer

    if tag not in COMMENDATION_TAGS:
        raise HTTPException(status_code=422, detail=f"Unknown tag. Use one of: {', '.join(COMMENDATION_TAGS)}.")
    room = db.scalar(select(MatchRoom).where(MatchRoom.id == room_id, MatchRoom.community_id == community_id))
    if not room:
        raise HTTPException(status_code=404, detail="Match room not found.")
    if room.status not in ("FINALIZED", "PLAYED", "RESULT_RECORDED", "ANALYZED"):
        raise HTTPException(status_code=409, detail="Commendations open once the lineup is finalized.")
    in_room = db.scalar(
        select(MatchRoomPlayer).where(MatchRoomPlayer.room_id == room_id, MatchRoomPlayer.community_player_id == to_cp_id)
    )
    if not in_room:
        raise HTTPException(status_code=422, detail="That player was not in this match.")
    exists = db.scalar(
        select(Commendation).where(
            Commendation.room_id == room_id,
            Commendation.from_user_id == principal.id,
            Commendation.to_community_player_id == to_cp_id,
            Commendation.tag == tag,
        )
    )
    if not exists:
        db.add(
            Commendation(
                community_id=community_id, room_id=room_id, from_user_id=principal.id, to_community_player_id=to_cp_id, tag=tag
            )
        )
        db.commit()
    return {"ok": True, "summary": commendation_summary(db, to_cp_id)}


def growth_report(db: Session, community_id: str, community_player_id: str) -> dict:
    cp = _load_cp(db, community_id, community_player_id)
    active = db.scalar(
        select(GrowthPlan)
        .where(GrowthPlan.community_player_id == cp.id, GrowthPlan.status == "ACTIVE")
        .order_by(GrowthPlan.created_at.desc())
    )
    past = db.scalars(
        select(GrowthPlan)
        .where(GrowthPlan.community_player_id == cp.id, GrowthPlan.status != "ACTIVE")
        .order_by(GrowthPlan.created_at.desc())
        .limit(5)
    ).all()
    rating = player_history(db, community_id, cp.id)
    return {
        "community_player_id": cp.id,
        "display_name": cp.display_name,
        "diagnosis": diagnose(db, community_id, cp.id),
        "trends": trends(db, cp.id),
        "rating_history": rating.get("history", []),
        "active_plan": plan_out(db, active) if active else None,
        "completed_plans": [
            {"id": p.id, "focus_key": p.focus_key, "status": p.status, "created_at": p.created_at, "closed_at": p.closed_at}
            for p in past
        ],
        "commendations": commendation_summary(db, cp.id),
        "commendation_tags": list(COMMENDATION_TAGS),
    }
