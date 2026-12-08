"""Outcome-based skill ratings learned from StackForge's own recorded 5v5 results.

Model: OpenSkill Plackett-Luce (a Bayesian, TrueSkill-like rating for team games). Each player
has a skill estimate ``mu`` and an uncertainty ``sigma``. Every recorded match updates the ten
players involved; the round score feeds the margin-of-victory adjustment so a 13-2 moves ratings
more than a 13-11.

Cold start: a player's first rating is seeded from the composite StackForge strength recorded in
the generation snapshot of their first match (``mu0 = 25 + (strength - 50) * PRIOR_SCALE``), with
full default uncertainty. Real outcomes then take over quickly.

Evaluation: ``backtest`` replays results in time order and, before each match, records the
model's predicted probability that Team A wins. It reports Brier score and log loss against the
coin-flip baselines (0.25 and 0.693), plus a coarse calibration table. Only past matches are ever
used to predict a match, so the numbers are honest out-of-sample estimates.

Ratings are recomputed from results on demand (a few hundred matches replay in milliseconds), so
there is no rating table to migrate or drift out of sync.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime

from openskill.models import PlackettLuce
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CommunityPlayer, MatchResult, TeamGeneration

RATING_MODEL_VERSION = "openskill_pl_margin3_v1"
DEFAULT_MU = 25.0
DEFAULT_SIGMA = 25.0 / 3.0
PRIOR_SCALE = 0.25
MARGIN_ROUNDS = 3.0
MIN_GAMES_FOR_BALANCER = 3
BASELINE_BRIER = 0.25
BASELINE_LOG_LOSS = math.log(2.0)

_model = PlackettLuce(mu=DEFAULT_MU, sigma=DEFAULT_SIGMA, margin=MARGIN_ROUNDS)


@dataclass
class PlayerRating:
    community_player_id: str
    mu: float = DEFAULT_MU
    sigma: float = DEFAULT_SIGMA
    games: int = 0
    wins: int = 0
    losses: int = 0
    ties: int = 0
    history: list[dict] = field(default_factory=list)

    @property
    def conservative(self) -> float:
        """Display skill: mu - 3*sigma (rises as the system becomes confident)."""
        return self.mu - 3.0 * self.sigma


@dataclass
class MatchOutcome:
    result_id: str
    played_at: datetime | None
    team_a: list[str]
    team_b: list[str]
    score_a: int
    score_b: int
    winner: str  # A | B | TIE
    prior_strength: dict[str, float]
    map_played: str | None = None


def _team_ratings(ids: list[str], book: dict[str, PlayerRating]):
    return [_model.rating(mu=book[i].mu, sigma=book[i].sigma, name=i) for i in ids]


def predict_team_a_win(team_a: list[str], team_b: list[str], book: dict[str, PlayerRating]) -> float:
    for pid in list(team_a) + list(team_b):
        book.setdefault(pid, PlayerRating(community_player_id=pid))
    probs = _model.predict_win([_team_ratings(list(team_a), book), _team_ratings(list(team_b), book)])
    return float(probs[0])


def _seed(book: dict[str, PlayerRating], pid: str, prior_strength: float | None) -> None:
    if pid in book:
        return
    mu = DEFAULT_MU
    if prior_strength is not None:
        mu = DEFAULT_MU + (float(prior_strength) - 50.0) * PRIOR_SCALE
    book[pid] = PlayerRating(community_player_id=pid, mu=mu)


def load_outcomes(db: Session, community_id: str) -> list[MatchOutcome]:
    rows = db.execute(
        select(MatchResult, TeamGeneration)
        .join(TeamGeneration, TeamGeneration.id == MatchResult.generation_id)
        .where(MatchResult.community_id == community_id, MatchResult.validation_status == "CONFIRMED")
        .order_by(MatchResult.played_at.asc(), MatchResult.created_at.asc())
    ).all()
    outcomes: list[MatchOutcome] = []
    for res, gen in rows:
        try:
            team_a = list(json.loads(gen.team_a_ids_json))
            team_b = list(json.loads(gen.team_b_ids_json))
        except (json.JSONDecodeError, TypeError):
            continue
        if len(team_a) != 5 or len(team_b) != 5:
            continue
        prior: dict[str, float] = {}
        try:
            for item in json.loads(gen.input_snapshot_json or "[]"):
                if isinstance(item, dict) and item.get("normalized_strength") is not None:
                    prior[str(item["id"])] = float(item["normalized_strength"])
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        outcomes.append(
            MatchOutcome(
                result_id=res.id,
                played_at=res.played_at,
                team_a=team_a,
                team_b=team_b,
                score_a=res.team_a_score,
                score_b=res.team_b_score,
                winner=res.winner_side,
                prior_strength=prior,
                map_played=res.map_played,
            )
        )
    return outcomes


def replay(outcomes: list[MatchOutcome]) -> tuple[dict[str, PlayerRating], list[dict]]:
    """Replay outcomes in order. Returns final ratings and per-match pre-game predictions."""
    book: dict[str, PlayerRating] = {}
    predictions: list[dict] = []
    for oc in outcomes:
        for pid in oc.team_a + oc.team_b:
            _seed(book, pid, oc.prior_strength.get(pid))
        p_a = predict_team_a_win(oc.team_a, oc.team_b, book)
        actual = 1.0 if oc.winner == "A" else 0.0 if oc.winner == "B" else 0.5
        predictions.append(
            {
                "result_id": oc.result_id,
                "played_at": oc.played_at.isoformat() if oc.played_at else None,
                "predicted_team_a_win": round(p_a, 4),
                "actual_team_a": actual,
                "score": f"{oc.score_a}-{oc.score_b}",
                "map_played": oc.map_played,
            }
        )
        ranks = [1, 1] if oc.winner == "TIE" else ([1, 2] if oc.winner == "A" else [2, 1])
        new_a, new_b = _model.rate(
            [_team_ratings(oc.team_a, book), _team_ratings(oc.team_b, book)],
            ranks=ranks if oc.winner == "TIE" else None,
            scores=None if oc.winner == "TIE" else [oc.score_a, oc.score_b],
        )
        for team_ids, new_team, side in ((oc.team_a, new_a, "A"), (oc.team_b, new_b, "B")):
            for pid, r in zip(team_ids, new_team, strict=True):
                pr = book[pid]
                delta = r.mu - pr.mu
                pr.mu, pr.sigma = float(r.mu), float(r.sigma)
                pr.games += 1
                if oc.winner == "TIE":
                    pr.ties += 1
                elif oc.winner == side:
                    pr.wins += 1
                else:
                    pr.losses += 1
                pr.history.append(
                    {
                        "result_id": oc.result_id,
                        "played_at": oc.played_at.isoformat() if oc.played_at else None,
                        "mu": round(pr.mu, 3),
                        "sigma": round(pr.sigma, 3),
                        "delta": round(delta, 3),
                    }
                )
    return book, predictions


def score_predictions(predictions: list[dict]) -> dict:
    """Brier score, log loss and calibration of pre-game predictions (ties excluded)."""
    decided = [p for p in predictions if p["actual_team_a"] in (0.0, 1.0)]
    n = len(decided)
    if n == 0:
        return {
            "matches_scored": 0,
            "brier": None,
            "log_loss": None,
            "accuracy": None,
            "baseline_brier": BASELINE_BRIER,
            "baseline_log_loss": round(BASELINE_LOG_LOSS, 4),
            "brier_skill_score": None,
            "calibration": [],
        }
    eps = 1e-6
    brier = sum((p["predicted_team_a_win"] - p["actual_team_a"]) ** 2 for p in decided) / n
    log_loss = -sum(
        math.log(max(eps, p["predicted_team_a_win"])) if p["actual_team_a"] == 1.0
        else math.log(max(eps, 1.0 - p["predicted_team_a_win"]))
        for p in decided
    ) / n
    correct = sum(
        1 for p in decided
        if (p["predicted_team_a_win"] > 0.5 and p["actual_team_a"] == 1.0)
        or (p["predicted_team_a_win"] < 0.5 and p["actual_team_a"] == 0.0)
    )
    confident = sum(1 for p in decided if p["predicted_team_a_win"] != 0.5)

    # Calibration in terms of the favourite's predicted probability (0.5-1.0), in 4 buckets.
    buckets = [(0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)]
    calibration = []
    for lo, hi in buckets:
        items = []
        for p in decided:
            fav = max(p["predicted_team_a_win"], 1 - p["predicted_team_a_win"])
            fav_won = (p["predicted_team_a_win"] >= 0.5) == (p["actual_team_a"] == 1.0)
            if lo <= fav < hi:
                items.append((fav, fav_won))
        if items:
            calibration.append(
                {
                    "bucket": f"{int(lo * 100)}-{min(100, int(hi * 100))}%",
                    "matches": len(items),
                    "mean_predicted": round(sum(f for f, _ in items) / len(items), 3),
                    "favourite_win_rate": round(sum(1 for _, w in items if w) / len(items), 3),
                }
            )
    return {
        "matches_scored": n,
        "brier": round(brier, 4),
        "log_loss": round(log_loss, 4),
        "accuracy": round(correct / confident, 3) if confident else None,
        "baseline_brier": BASELINE_BRIER,
        "baseline_log_loss": round(BASELINE_LOG_LOSS, 4),
        "brier_skill_score": round(1.0 - brier / BASELINE_BRIER, 3),
        "calibration": calibration,
    }


def community_ratings(db: Session, community_id: str) -> dict[str, PlayerRating]:
    book, _ = replay(load_outcomes(db, community_id))
    return book


def leaderboard(db: Session, community_id: str) -> dict:
    outcomes = load_outcomes(db, community_id)
    book, predictions = replay(outcomes)
    names = {
        cp.id: cp.display_name
        for cp in db.scalars(select(CommunityPlayer).where(CommunityPlayer.community_id == community_id)).all()
    }
    rows = sorted(book.values(), key=lambda r: r.conservative, reverse=True)
    return {
        "model_version": RATING_MODEL_VERSION,
        "matches_used": len(outcomes),
        "min_games_for_balancer": MIN_GAMES_FOR_BALANCER,
        "players": [
            {
                "community_player_id": r.community_player_id,
                "display_name": names.get(r.community_player_id, "Unknown player"),
                "mu": round(r.mu, 2),
                "sigma": round(r.sigma, 2),
                "conservative_skill": round(r.conservative, 2),
                "games": r.games,
                "wins": r.wins,
                "losses": r.losses,
                "ties": r.ties,
                "provisional": r.games < MIN_GAMES_FOR_BALANCER,
                "recent_trend": round(sum(h["delta"] for h in r.history[-5:]), 2),
            }
            for r in rows
        ],
        "backtest": score_predictions(predictions),
    }


def player_history(db: Session, community_id: str, community_player_id: str) -> dict:
    book = community_ratings(db, community_id)
    r = book.get(community_player_id)
    if r is None:
        return {"community_player_id": community_player_id, "games": 0, "history": []}
    return {
        "community_player_id": community_player_id,
        "mu": round(r.mu, 2),
        "sigma": round(r.sigma, 2),
        "conservative_skill": round(r.conservative, 2),
        "games": r.games,
        "history": r.history,
    }


@dataclass
class BalancerRatings:
    """What the optimizer needs: a win-probability function and how much to trust it."""

    book: dict[str, PlayerRating]
    coverage: float  # 0..1 share of roster with >= MIN_GAMES_FOR_BALANCER rated games

    def win_prob(self, team_a: tuple[str, ...] | list[str], team_b: tuple[str, ...] | list[str]) -> float:
        return predict_team_a_win(list(team_a), list(team_b), self.book)


def balancer_ratings_for_roster(
    db: Session,
    community_id: str,
    roster_ids: list[str],
    prior_strength: dict[str, float | None] | None = None,
) -> BalancerRatings | None:
    book = community_ratings(db, community_id)
    if not book:
        return None
    for pid in roster_ids:  # unrated roster players start from their composite strength prior
        _seed(book, pid, (prior_strength or {}).get(pid))
    established = sum(1 for pid in roster_ids if book.get(pid) and book[pid].games >= MIN_GAMES_FOR_BALANCER)
    coverage = established / max(1, len(roster_ids))
    if coverage == 0:
        return None
    return BalancerRatings(book=book, coverage=coverage)
