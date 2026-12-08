from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.main import app
from app.migrations import run_migrations
from app.optimizer.engine import optimize_teams
from app.optimizer.normalizer import PlayerInput
from app.services import outcome_rating, player_service, secrets_service
from app.services.outcome_rating import MatchOutcome, replay, score_predictions

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _synthetic_outcomes(n: int, skill: dict[str, float], seed: int = 7) -> list[MatchOutcome]:
    """Random 5v5 splits whose winner follows hidden skill (stronger team wins ~80%)."""
    rng = random.Random(seed)
    ids = list(skill)
    out = []
    for i in range(n):
        rng.shuffle(ids)
        a, b = ids[:5], ids[5:]
        diff = sum(skill[x] for x in a) - sum(skill[x] for x in b)
        p_a = 1 / (1 + 10 ** (-diff / 4))
        a_wins = rng.random() < p_a
        out.append(
            MatchOutcome(
                result_id=f"r{i}",
                played_at=T0 + timedelta(days=i),
                team_a=list(a),
                team_b=list(b),
                score_a=13 if a_wins else rng.randint(3, 11),
                score_b=rng.randint(3, 11) if a_wins else 13,
                winner="A" if a_wins else "B",
                prior_strength={},
            )
        )
    return out


def test_replay_learns_hidden_skill_order():
    skill = {f"p{i}": float(i) for i in range(10)}  # p9 strongest
    book, _ = replay(_synthetic_outcomes(120, skill))
    top3 = sorted(book.values(), key=lambda r: r.mu, reverse=True)[:3]
    assert {r.community_player_id for r in top3} <= {"p6", "p7", "p8", "p9"}
    assert book["p9"].mu > book["p0"].mu
    assert all(r.games == 120 for r in book.values())
    assert book["p9"].sigma < outcome_rating.DEFAULT_SIGMA


def test_backtest_beats_coin_flip_on_skill_driven_results():
    skill = {f"p{i}": float(i) for i in range(10)}
    _, preds = replay(_synthetic_outcomes(150, skill))
    scores = score_predictions(preds)
    assert scores["matches_scored"] == 150
    assert scores["brier"] < scores["baseline_brier"]
    assert scores["log_loss"] < scores["baseline_log_loss"]
    assert scores["brier_skill_score"] > 0
    assert scores["calibration"]


def test_first_prediction_uses_only_prior_and_ties_are_handled():
    oc = _synthetic_outcomes(1, {f"p{i}": 0.0 for i in range(10)})[0]
    oc.winner, oc.score_a, oc.score_b = "TIE", 12, 12
    book, preds = replay([oc])
    assert preds[0]["predicted_team_a_win"] == pytest.approx(0.5, abs=1e-6)
    assert all(r.ties == 1 for r in book.values())
    assert score_predictions(preds)["matches_scored"] == 0  # ties excluded from scoring


def test_composite_prior_seeds_cold_start():
    oc = _synthetic_outcomes(1, {f"p{i}": 0.0 for i in range(10)})[0]
    oc.prior_strength = {pid: (80.0 if pid in oc.team_a else 40.0) for pid in oc.team_a + oc.team_b}
    _, preds = replay([oc])
    assert preds[0]["predicted_team_a_win"] > 0.6


def _pin(pid: str, premier: int) -> PlayerInput:
    return PlayerInput(
        community_player_id=pid, display_name=pid, steam_id64=None, identity_status="MANUAL_ONLY",
        premier_rating=premier,
    )


def test_optimizer_uses_win_probability_when_ratings_cover_roster():
    # Composite data says everyone is equal, but outcome ratings say p0/p1 are much stronger.
    players = [_pin(f"p{i}", 15000) for i in range(10)]
    strong = {"p0", "p1"}

    def win_prob(a, b):
        return 0.5 + 0.2 * (len(strong & set(a)) - len(strong & set(b))) / 2

    res = optimize_teams(players, seed=3, win_prob_fn=win_prob, rating_coverage=1.0)
    rec = res.recommended
    assert len(strong & set(rec.team_a_ids)) == 1  # the two strong players are split up
    assert rec.predicted_team_a_win == pytest.approx(0.5)
    assert rec.objective_components["win_prob_penalty"] == 0.0
    assert res.explanation["predicted_team_a_win"] == pytest.approx(0.5)

    no_ratings = optimize_teams(players, seed=3)
    assert no_ratings.recommended.predicted_team_a_win is None
    assert "Not enough recorded results" in no_ratings.explanation["outcome_rating_note"]


@pytest.fixture()
def client_db(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    run_migrations(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as db:
        player_service.get_or_create_default_community(db)
    secrets_service.set_vault_path_for_tests(tmp_path / "vault.dpapi.json")

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    secrets_service.set_vault_path_for_tests(None)


def _play(client, pids, score_a, score_b, title):
    room = client.post("/api/rooms", json={"title": title}).json()
    client.put(f"/api/rooms/{room['id']}/roster", json={"community_player_ids": pids})
    gen = client.post(f"/api/rooms/{room['id']}/generate", json={"seed": 42}).json()["proposals"][0]
    client.post(f"/api/rooms/{room['id']}/finalize", json={"generation_id": gen["id"], "finalized_by": "Host"})
    client.post(f"/api/rooms/{room['id']}/played")
    r = client.post(
        f"/api/rooms/{room['id']}/result",
        json={"map_played": "de_cache", "team_a_score": score_a, "team_b_score": score_b},
    )
    assert r.status_code == 201, r.text
    return gen


def test_ratings_api_after_recorded_matches(client_db):
    client = client_db
    pids = []
    for i in range(10):
        r = client.post(
            "/api/players",
            json={"display_name": f"R{i}", "steam_id64": f"765611980000200{i:02d}", "premier_rating": 12000 + i * 500},
        )
        pids.append(r.json()["id"])

    for idx, (sa, sb) in enumerate([(13, 9), (11, 13), (13, 4), (13, 11)]):
        _play(client, pids, sa, sb, f"Night {idx}")

    board = client.get("/api/ratings").json()
    assert board["matches_used"] == 4
    assert len(board["players"]) == 10
    assert all(p["games"] == 4 for p in board["players"])
    assert board["players"][0]["conservative_skill"] >= board["players"][-1]["conservative_skill"]
    assert board["backtest"]["matches_scored"] == 4

    hist = client.get(f"/api/ratings/players/{pids[0]}").json()
    assert hist["games"] == 4 and len(hist["history"]) == 4

    # With >= MIN_GAMES_FOR_BALANCER results for everyone, new proposals carry a win prediction.
    gen = _play(client, pids, 13, 10, "Night 5")
    assert gen["explanation"]["predicted_team_a_win"] is not None
