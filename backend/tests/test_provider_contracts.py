from __future__ import annotations

import time

import httpx
import pytest

from app.providers.cswatch import CSWatchProvider
from app.providers.external import FaceitProvider, LeetifyProvider
from app.providers.steam import SteamProvider


@pytest.mark.anyio
async def test_steam_provider_contracts_with_mock_transport():
    calls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/ISteamUser/ResolveVanityURL/v1/"):
            return httpx.Response(200, json={"response": {"success": 1, "steamid": "76561198000077777"}})
        if request.url.path.endswith("/ISteamUser/GetPlayerSummaries/v2/"):
            return httpx.Response(
                200,
                json={
                    "response": {
                        "players": [
                            {
                                "steamid": "76561198000077777",
                                "personaname": "ContractPlayer",
                                "avatarfull": "https://avatars.steamstatic.com/test.jpg",
                                "profileurl": "https://steamcommunity.com/profiles/76561198000077777/",
                                "communityvisibilitystate": 3,
                            }
                        ]
                    }
                },
            )
        if request.url.path.endswith("/ISteamUser/GetPlayerBans/v1/"):
            return httpx.Response(
                200,
                json={
                    "players": [
                        {
                            "SteamId": "76561198000077777",
                            "VACBanned": True,
                            "NumberOfVACBans": 1,
                            "NumberOfGameBans": 0,
                            "DaysSinceLastBan": 45,
                            "CommunityBanned": False,
                            "EconomyBan": "none",
                        }
                    ]
                },
            )
        if request.url.path == "/profiles/76561198000088888/":
            return httpx.Response(
                200,
                text=(
                    "<profile>"
                    "<steamID>XmlPersona</steamID>"
                    "<avatarFull>https://avatars.steamstatic.com/xml.jpg</avatarFull>"
                    "<privacyState>public</privacyState>"
                    "</profile>"
                ),
            )
        return httpx.Response(404, json={})

    transport = httpx.MockTransport(_handler)
    steam = SteamProvider(api_key="test-steam-key", transport=transport)
    sid, status = await steam.resolve_vanity_url("contract")
    assert (sid, status) == ("76561198000077777", "OK")

    sums = await steam.fetch_summaries(["76561198000077777"])
    assert sums["76561198000077777"].status == "OK"
    assert sums["76561198000077777"].data["persona_name"] == "ContractPlayer"

    bans = await steam.fetch_bans(["76561198000077777"])
    assert bans["76561198000077777"].status == "FLAGGED"
    assert bans["76561198000077777"].data["number_of_vac_bans"] == 1

    # Keyless XML fallback contract + keyless GetPlayerBans fails closed
    steam_keyless = SteamProvider(api_key="", transport=transport)
    xml_sums = await steam_keyless.fetch_summaries(["76561198000088888"])
    assert xml_sums["76561198000088888"].status == "OK"
    assert xml_sums["76561198000088888"].data["persona_name"] == "XmlPersona"
    keyless_bans = await steam_keyless.fetch_bans(["76561198000088888"])
    assert keyless_bans["76561198000088888"].status == "NOT_CONFIGURED"


@pytest.mark.anyio
async def test_faceit_provider_contracts_with_mock_transport():
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/data/v4/players":
            if request.url.params.get("nickname") == "missing":
                return httpx.Response(404, json={})
            if request.url.params.get("nickname") == "kairo":
                return httpx.Response(
                    200,
                    json={
                        "player_id": "fc-123",
                        "nickname": "kairo",
                        "steam_id_64": "76561198000011111",
                        "faceit_url": "https://www.faceit.com/{lang}/players/kairo",
                        "games": {"cs2": {"faceit_elo": 2150, "skill_level": 10}},
                    },
                )
            if request.url.params.get("game_player_id") == "76561198000040404":
                return httpx.Response(404, json={})
            if request.url.params.get("game_player_id") == "76561198000042900":
                return httpx.Response(429, headers={"Retry-After": "0.1"}, json={"error": "rate_limited"})
            return httpx.Response(
                200,
                json={
                    "player_id": "fc-123",
                    "nickname": "kairo",
                    "faceit_url": "https://www.faceit.com/{lang}/players/kairo",
                    "games": {"cs2": {"faceit_elo": 2150, "skill_level": 10}},
                },
            )
        if request.url.path == "/data/v4/players/fc-123/stats/cs2":
            return httpx.Response(
                200,
                json={
                    "lifetime": {
                        "Matches": "120",
                        "Win Rate %": "55.5",
                        "Average K/D Ratio": "1.24",
                        "Average Headshots %": "48",
                        "ADR": "84.2",
                    }
                },
            )
        return httpx.Response(500, json={})

    faceit = FaceitProvider(api_key="fc-test-key", transport=httpx.MockTransport(_handler))
    ok = await faceit.fetch_by_steam_id64("76561198000011111")
    assert ok.status == "OK"
    assert ok.data["faceit_elo"] == 2150
    assert ok.data["combat_stats"]["adr"] == 84.2

    not_linked = await faceit.fetch_by_steam_id64("76561198000040404")
    assert not_linked.status == "NOT_LINKED"

    throttled = await faceit.fetch_by_steam_id64("76561198000042900")
    assert throttled.status == "RATE_LIMITED"
    assert throttled.retry_eligible is True

    nick_missing = await faceit.fetch_by_nickname("missing")
    assert nick_missing.status == "NOT_FOUND"

    nick_ok = await faceit.fetch_by_nickname("kairo")
    assert nick_ok.status == "OK"
    assert nick_ok.data["steam_id64"] == "76561198000011111"


@pytest.mark.anyio
async def test_cswatch_and_leetify_contracts_including_window_and_429():
    def _cw_handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.path.rsplit("/", 1)[-1]
        if sid == "76561198000040400":
            return httpx.Response(404)
        if sid == "76561198000042900":
            return httpx.Response(429)
        if sid == "76561198000000001":
            return httpx.Response(200, json={"stored": False, "riskLevel": "unknown"})
        if sid == "76561198000000002":
            return httpx.Response(
                200,
                json={
                    "reputationScore": 32,
                    "riskLevel": "high",
                    "convictionCount": 1,
                    "stale": True,
                    "storedAt": "2026-01-01T00:00:00Z",
                    "bans": {"vac": False, "gameBans": 0},
                },
            )
        return httpx.Response(
            200,
            json={"reputationScore": 92, "riskLevel": "low", "stored": True, "bans": {"vac": False, "gameBans": 0}},
        )

    cw = CSWatchProvider(transport=httpx.MockTransport(_cw_handler))
    assert (await cw.fetch_player("76561198000040400")).status == "NOT_FOUND"
    assert (await cw.fetch_player("76561198000042900")).status == "RATE_LIMITED"
    assert (await cw.fetch_player("76561198000000001")).status == "UNKNOWN"
    flagged = await cw.fetch_player("76561198000000002")
    assert flagged.status == "FLAGGED"
    assert flagged.freshness == "STALE"
    assert flagged.data["steam_data_freshness"] == "STALE"

    # Simulate 25 recent timestamps inside 60s sliding window -> 26th triggers RATE_LIMITED without HTTP call
    now = time.monotonic()
    CSWatchProvider._request_timestamps.clear()
    CSWatchProvider._request_timestamps.extend([now] * 25)
    capped = await cw.fetch_player("76561198000000009")
    assert capped.status == "RATE_LIMITED"

    # Leetify 429 with long Retry-After (>5s) stops retrying promptly and marks retry_eligible
    def _lt_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("steam64_id") == "76561198000042999":
            return httpx.Response(429, headers={"Retry-After": "60"})
        if request.url.params.get("steam64_id") == "76561198000000403":
            return httpx.Response(200, json={"id": "lt-priv", "privacy_mode": "private"})
        return httpx.Response(404)

    lt = LeetifyProvider(transport=httpx.MockTransport(_lt_handler))
    res_429 = await lt.fetch_by_steam_id64("76561198000042999")
    assert res_429.status == "RATE_LIMITED"
    assert res_429.retry_eligible is True
    assert (await lt.fetch_by_steam_id64("76561198000000403")).status == "PRIVATE"
    assert (await lt.fetch_by_steam_id64("76561198000000404")).status == "NOT_LINKED"
