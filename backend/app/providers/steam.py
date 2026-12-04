from __future__ import annotations

from typing import Any

import defusedxml.ElementTree as ET
import httpx

from app.config import get_settings
from app.providers.base import ProviderResult
from app.services.secrets_service import get_secret


class SteamProvider:
    """
    Server-side Steam adapter:
    - Uses Steam Web API (`STEAM_API_KEY` env or OS DPAPI secret vault) when configured.
    - Falls back to Valve's public read-only Steam Community XML feed (`?xml=1`)
      for vanity resolution and public persona/avatar summaries when no key is configured.
    - Never fakes GetPlayerBans when no key is configured (`NOT_CONFIGURED`).
    """

    BASE_URL = "https://api.steampowered.com"
    COMMUNITY_URL = "https://steamcommunity.com"

    def __init__(
        self,
        api_key: str | None = None,
        timeout: float | None = None,
        use_public_xml: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        settings = get_settings()
        self.api_key = api_key if api_key is not None else (get_secret("steam") or settings.steam_api_key)
        self.timeout = timeout if timeout is not None else max(settings.provider_timeout_seconds, 6.0)
        self.use_public_xml = use_public_xml
        self.transport = transport

    def _client(self, *, follow_redirects: bool = False) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": self.timeout, "follow_redirects": follow_redirects}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    async def _resolve_vanity_xml(self, vanity_name: str) -> tuple[str | None, str]:
        if not self.use_public_xml:
            return None, "NOT_CONFIGURED"
        try:
            async with self._client(follow_redirects=True) as client:
                resp = await client.get(f"{self.COMMUNITY_URL}/id/{vanity_name}/?xml=1")
            if resp.status_code == 404:
                return None, "NOT_FOUND"
            if resp.status_code != 200:
                return None, "UNAVAILABLE"
            root = ET.fromstring(resp.text)
            if root.findtext("error"):
                return None, "NOT_FOUND"
            sid = (root.findtext("steamID64") or "").strip()
            if sid and sid.isdigit() and len(sid) == 17:
                return sid, "OK"
            return None, "NOT_FOUND"
        except Exception:
            return None, "UNAVAILABLE"

    async def resolve_vanity_url(self, vanity_name: str) -> tuple[str | None, str]:
        if not self.api_key:
            return await self._resolve_vanity_xml(vanity_name)
        try:
            async with self._client() as client:
                resp = await client.get(
                    f"{self.BASE_URL}/ISteamUser/ResolveVanityURL/v1/",
                    params={"key": self.api_key, "vanityurl": vanity_name},
                )
            if resp.status_code != 200:
                return await self._resolve_vanity_xml(vanity_name)
            payload = resp.json().get("response", {})
            if payload.get("success") == 1 and payload.get("steamid"):
                return str(payload["steamid"]), "OK"
            return None, "NOT_FOUND"
        except Exception:
            return await self._resolve_vanity_xml(vanity_name)

    async def _fetch_summary_xml(self, steam_id64: str) -> ProviderResult:
        if not self.use_public_xml:
            return ProviderResult(
                provider="steam_profile",
                status="NOT_CONFIGURED",
                summary="Steam API key not configured (manual/cached mode active).",
            )
        try:
            async with self._client(follow_redirects=True) as client:
                resp = await client.get(f"{self.COMMUNITY_URL}/profiles/{steam_id64}/?xml=1")
            if resp.status_code == 404:
                return ProviderResult(
                    provider="steam_profile",
                    status="NOT_FOUND",
                    summary="Steam profile not found for SteamID64.",
                )
            if resp.status_code == 429:
                return ProviderResult(
                    provider="steam_profile",
                    status="RATE_LIMITED",
                    failure_reason="HTTP 429 rate limited by Steam Community XML",
                    retry_eligible=True,
                    summary="Steam public XML rate limit reached (HTTP 429).",
                )
            if resp.status_code != 200:
                return ProviderResult(
                    provider="steam_profile",
                    status="UNAVAILABLE",
                    failure_reason=f"HTTP {resp.status_code} from Steam public XML",
                    retry_eligible=resp.status_code >= 500,
                    summary=f"Steam public XML unavailable (HTTP {resp.status_code}).",
                )
            root = ET.fromstring(resp.text)
            if root.findtext("error"):
                return ProviderResult(
                    provider="steam_profile",
                    status="NOT_FOUND",
                    summary="Steam profile not found.",
                )
            persona = root.findtext("steamID")
            avatar = root.findtext("avatarFull") or root.findtext("avatarMedium")
            priv = (root.findtext("privacyState") or "").strip().lower()
            vis_label = "Public" if priv == "public" else ("Private/FriendsOnly" if priv else "Unknown")
            return ProviderResult(
                provider="steam_profile",
                status="OK",
                summary=f"{persona or 'Steam User'} ({vis_label} via public Steam XML)",
                data={
                    "persona_name": persona,
                    "avatar_url": avatar,
                    "profile_url": f"https://steamcommunity.com/profiles/{steam_id64}",
                    "visibility": vis_label,
                    "source": "steam_community_xml",
                },
            )
        except Exception as exc:
            return ProviderResult(
                provider="steam_profile",
                status="UNAVAILABLE",
                failure_reason=str(exc)[:250] or "Steam public XML request timed out or failed.",
                retry_eligible=True,
                summary="Steam public XML request timed out or failed.",
            )

    async def fetch_summaries(self, steam_ids: list[str]) -> dict[str, ProviderResult]:
        if not steam_ids:
            return {}
        if not self.api_key:
            results: dict[str, ProviderResult] = {}
            for sid in steam_ids:
                results[sid] = await self._fetch_summary_xml(sid)
            return results
        try:
            async with self._client() as client:
                resp = await client.get(
                    f"{self.BASE_URL}/ISteamUser/GetPlayerSummaries/v2/",
                    params={"key": self.api_key, "steamids": ",".join(steam_ids[:100])},
                )
            if resp.status_code == 429:
                return {
                    sid: ProviderResult(
                        provider="steam_profile",
                        status="RATE_LIMITED",
                        failure_reason="HTTP 429 rate limited by Steam Web API",
                        retry_eligible=True,
                        summary="Steam summaries rate limit reached (HTTP 429).",
                    )
                    for sid in steam_ids
                }
            if resp.status_code != 200:
                return {
                    sid: ProviderResult(
                        provider="steam_profile",
                        status="UNAVAILABLE",
                        failure_reason=f"HTTP {resp.status_code} from Steam summaries API",
                        retry_eligible=resp.status_code >= 500,
                        summary=f"Steam summaries unavailable (HTTP {resp.status_code}).",
                    )
                    for sid in steam_ids
                }
            players = resp.json().get("response", {}).get("players", [])
            by_id = {str(p.get("steamid")): p for p in players if p.get("steamid")}
            results = {}
            for sid in steam_ids:
                p = by_id.get(sid)
                if not p:
                    results[sid] = ProviderResult(
                        provider="steam_profile",
                        status="UNKNOWN",
                        summary="Steam profile not returned for SteamID64.",
                    )
                else:
                    visibility = p.get("communityvisibilitystate")
                    vis_label = "Public" if visibility == 3 else "Private/Limited"
                    results[sid] = ProviderResult(
                        provider="steam_profile",
                        status="OK",
                        summary=f"{p.get('personaname', 'Unknown')} ({vis_label} profile)",
                        data={
                            "persona_name": p.get("personaname"),
                            "avatar_url": p.get("avatarfull") or p.get("avatarmedium"),
                            "profile_url": p.get("profileurl"),
                            "visibility": vis_label,
                            "source": "steam_web_api",
                        },
                    )
            return results
        except Exception as exc:
            return {
                sid: ProviderResult(
                    provider="steam_profile",
                    status="UNAVAILABLE",
                    failure_reason=str(exc)[:250] or "Steam summaries request timed out or failed.",
                    retry_eligible=True,
                    summary="Steam summaries request timed out or failed.",
                )
                for sid in steam_ids
            }

    async def fetch_bans(self, steam_ids: list[str]) -> dict[str, ProviderResult]:
        """
        Fetches Steam ban fields via official GetPlayerBans when STEAM_API_KEY is configured.
        Never fabricates ban check status when unconfigured.
        """
        if not steam_ids:
            return {}
        if not self.api_key:
            return {
                sid: ProviderResult(
                    provider="steam_bans",
                    status="NOT_CONFIGURED",
                    summary="Steam API key not configured; official GetPlayerBans not checked.",
                )
                for sid in steam_ids
            }
        try:
            async with self._client() as client:
                resp = await client.get(
                    f"{self.BASE_URL}/ISteamUser/GetPlayerBans/v1/",
                    params={"key": self.api_key, "steamids": ",".join(steam_ids[:100])},
                )
            if resp.status_code == 429:
                return {
                    sid: ProviderResult(
                        provider="steam_bans",
                        status="RATE_LIMITED",
                        failure_reason="HTTP 429 rate limited by Steam Web API",
                        retry_eligible=True,
                        summary="Steam bans endpoint rate limit reached (HTTP 429).",
                    )
                    for sid in steam_ids
                }
            if resp.status_code != 200:
                return {
                    sid: ProviderResult(
                        provider="steam_bans",
                        status="UNAVAILABLE",
                        failure_reason=f"HTTP {resp.status_code} from Steam bans API",
                        retry_eligible=resp.status_code >= 500,
                        summary=f"Steam bans endpoint unavailable (HTTP {resp.status_code}).",
                    )
                    for sid in steam_ids
                }
            players = resp.json().get("players", [])
            by_id: dict[str, dict[str, Any]] = {str(p.get("SteamId")): p for p in players if p.get("SteamId")}
            results: dict[str, ProviderResult] = {}
            for sid in steam_ids:
                b = by_id.get(sid)
                if not b:
                    results[sid] = ProviderResult(
                        provider="steam_bans",
                        status="UNKNOWN",
                        summary="No ban entry returned by Steam at check time.",
                    )
                    continue
                vac_count = int(b.get("NumberOfVACBans", 0) or 0)
                game_count = int(b.get("NumberOfGameBans", 0) or 0)
                days_since = b.get("DaysSinceLastBan")
                econ = b.get("EconomyBan", "none")
                comm = bool(b.get("CommunityBanned", False))
                has_ban = vac_count > 0 or game_count > 0 or comm or (econ and econ != "none")
                if has_ban:
                    parts = []
                    if vac_count > 0:
                        parts.append(f"{vac_count} VAC ban(s)")
                    if game_count > 0:
                        parts.append(f"{game_count} game ban(s) (game context unavailable from endpoint)")
                    if comm:
                        parts.append("community ban")
                    if econ and econ != "none":
                        parts.append(f"economy ban: {econ}")
                    if days_since is not None and (vac_count > 0 or game_count > 0):
                        parts.append(f"last ban {days_since}d ago")
                    summary = "Steam reports: " + ", ".join(parts) + "."
                    status = "FLAGGED"
                else:
                    summary = "No Steam VAC/game ban record found by Steam API at check time."
                    status = "OK"
                results[sid] = ProviderResult(
                    provider="steam_bans",
                    status=status,
                    summary=summary,
                    data={
                        "vac_banned": bool(b.get("VACBanned", False)),
                        "number_of_vac_bans": vac_count,
                        "number_of_game_bans": game_count,
                        "days_since_last_ban": days_since,
                        "community_banned": comm,
                        "economy_ban": econ,
                    },
                )
            return results
        except Exception as exc:
            return {
                sid: ProviderResult(
                    provider="steam_bans",
                    status="UNAVAILABLE",
                    failure_reason=str(exc)[:250] or "Steam bans request timed out or failed.",
                    retry_eligible=True,
                    summary="Steam bans request timed out or failed.",
                )
                for sid in steam_ids
            }
