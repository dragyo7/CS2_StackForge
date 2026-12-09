from __future__ import annotations

import io
from unittest.mock import patch

from app.services import demo_ingest_service as demo_service
from app.services import growth_service
from app.services.demo_parser import rows_to_parsed
from tests.test_demo_pipeline import SIDS, _awpy_rows, _register_players, demo_client  # noqa: F401


def _parser(improve_d0: bool = False):
    def parse(_path):
        rows = _awpy_rows()
        if improve_d0:
            rows[0].update(
                adr=98.0, kast=86.0, traded_deaths=12, opening_kills=5, opening_deaths=1,
                utility_damage=260, enemies_flashed=16, clutches_won=2,
            )
        return rows_to_parsed(rows, parser_version="awpy-test", map_name="de_mirage", rounds_played=22)

    return parse


def _upload(client, n: int, improve=False):
    with patch.object(demo_service, "run_parser", _parser(improve)):
        r = client.post("/api/demos", files={"file": (f"m{n}.dem", io.BytesIO(f"PBDEMS2-{n}-{improve}".encode()), "application/octet-stream")})
    assert r.status_code == 202, r.text


def test_sample_gate_blocks_findings_and_plans(demo_client):  # noqa: F811
    client, _ = demo_client
    ids = _register_players(client)
    _upload(client, 1)  # 22 rounds < MIN_ROUNDS
    rep = client.get(f"/api/growth/players/{ids[0]}").json()
    assert rep["diagnosis"]["sample"]["gate_met"] is False
    assert rep["diagnosis"]["findings"] == []
    r = client.post(f"/api/growth/players/{ids[0]}/plan")
    assert r.status_code == 422 and "rounds" in r.json()["detail"]


def test_diagnosis_plan_and_progress_loop(demo_client):  # noqa: F811
    client, _ = demo_client
    ids = _register_players(client)
    for n in range(2):
        _upload(client, n)

    rep = client.get(f"/api/growth/players/{ids[0]}").json()
    diag = rep["diagnosis"]
    assert diag["sample"]["gate_met"] is True and diag["sample"]["rounds"] == 44
    keys = [f["key"] for f in diag["findings"]]
    assert "untraded_death_pct" in keys and "adr" in keys
    untraded = next(f for f in diag["findings"] if f["key"] == "untraded_death_pct")
    assert untraded["text"].startswith("You died untraded in 22 of 30 deaths")
    assert diag["findings"] == sorted(diag["findings"], key=lambda f: f["priority"], reverse=True)
    assert len(rep["trends"]) == 2

    # Strong player gets strengths, not weaknesses
    strong = client.get(f"/api/growth/players/{ids[9]}").json()["diagnosis"]
    assert strong["strengths"] and not any(f["key"] == "adr" for f in strong["findings"])

    plan = client.post(f"/api/growth/players/{ids[0]}/plan")
    assert plan.status_code == 201, plan.text
    body = plan.json()
    p = body["plan"]
    assert p["focus_key"] == diag["findings"][0]["key"]
    assert p["drills"] and p["process_goal"] and p["demo_review_checklist"]
    assert p["daily_minutes_cap"] <= 30
    assert body["matches_since_start"] == 0 and body["progress_to_target"] is None

    # Next matches: the player improves; progress moves toward the target
    for n in range(10, 13):
        _upload(client, n, improve=True)
    active = client.get(f"/api/growth/players/{ids[0]}").json()["active_plan"]
    assert active["matches_since_start"] == 3
    assert active["progress_to_target"] > 0
    assert active["target_reached"] is True

    # A new plan replaces the old one; completing works
    done = client.post(f"/api/growth/plans/{active['id']}/complete")
    assert done.status_code == 200 and done.json()["status"] == "COMPLETED"


def test_commendations_positive_only_and_deduplicated(demo_client):  # noqa: F811
    client, _ = demo_client
    ids = _register_players(client)
    room = client.post("/api/rooms", json={"title": "Comms night"}).json()
    client.put(f"/api/rooms/{room['id']}/roster", json={"community_player_ids": ids})
    gen = client.post(f"/api/rooms/{room['id']}/generate", json={"seed": 1}).json()["proposals"][0]

    early = client.post(f"/api/rooms/{room['id']}/commendations", json={"to_community_player_id": ids[2], "tag": "great_comms"})
    assert early.status_code == 409  # not finalized yet

    client.post(f"/api/rooms/{room['id']}/finalize", json={"generation_id": gen["id"], "finalized_by": "Host"})
    bad = client.post(f"/api/rooms/{room['id']}/commendations", json={"to_community_player_id": ids[2], "tag": "worst_player"})
    assert bad.status_code == 422
    for _ in range(2):
        ok = client.post(f"/api/rooms/{room['id']}/commendations", json={"to_community_player_id": ids[2], "tag": "great_comms"})
        assert ok.status_code == 201
    assert ok.json()["summary"] == [{"tag": "great_comms", "count": 1}]
    assert client.get(f"/api/growth/players/{ids[2]}").json()["commendations"][0]["count"] == 1
    assert "worst_player" not in growth_service.COMMENDATION_TAGS
