"""Thin, swappable wrapper around awpy for turning a CS2 .dem file into scoreboard rows.

awpy 3.x (Rust core, Polars output, Python >= 3.11) computes ADR, KAST, opening duels, trades
(5.25 s window), clutches, multi-kills and utility stats. The parser version is pinned in
requirements.txt and recorded on every parsed demo, so a Valve update that breaks parsing can be
fixed by upgrading awpy and re-parsing the stored raw files.

Chat is never requested from the parser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


class DemoParseError(RuntimeError):
    pass


@dataclass
class ParsedPlayerLine:
    steam_id64: str | None
    name: str
    team_side: str | None
    rounds_played: int
    kills: int
    deaths: int
    assists: int
    adr: float | None
    kast: float | None
    headshot_pct: float | None
    opening_kills: int
    opening_deaths: int
    traded_deaths: int
    flash_assists: int
    utility_damage: int
    flashes_thrown: int
    enemies_flashed: int
    flash_duration_dealt: float | None
    clutches_played: int
    clutches_won: int
    multi_kill_rounds: int


@dataclass
class ParsedDemo:
    parser_version: str
    map_name: str | None
    rounds_played: int
    players: list[ParsedPlayerLine] = field(default_factory=list)


def _int(row: dict, key: str) -> int:
    val = row.get(key)
    try:
        return int(val) if val is not None else 0
    except (TypeError, ValueError):
        return 0


def _float(row: dict, key: str) -> float | None:
    val = row.get(key)
    try:
        return round(float(val), 3) if val is not None else None
    except (TypeError, ValueError):
        return None


def rows_to_parsed(
    stats_rows: list[dict],
    *,
    parser_version: str,
    map_name: str | None,
    rounds_played: int,
    sides: dict[str, str] | None = None,
) -> ParsedDemo:
    """Convert awpy ``Demo.stats`` rows (as dicts) to ParsedDemo. Bots (steamid 0) are skipped."""
    players: list[ParsedPlayerLine] = []
    for row in stats_rows:
        sid_raw = row.get("steamid")
        sid = str(int(sid_raw)) if sid_raw not in (None, "", 0, "0") else None
        if sid is None:
            continue
        players.append(
            ParsedPlayerLine(
                steam_id64=sid,
                name=str(row.get("name") or sid)[:120],
                team_side=(sides or {}).get(sid),
                rounds_played=_int(row, "rounds_played") or rounds_played,
                kills=_int(row, "kills"),
                deaths=_int(row, "deaths"),
                assists=_int(row, "assists"),
                adr=_float(row, "adr"),
                kast=_float(row, "kast"),
                headshot_pct=_float(row, "headshot_pct"),
                opening_kills=_int(row, "opening_kills"),
                opening_deaths=_int(row, "opening_deaths"),
                traded_deaths=_int(row, "traded_deaths"),
                flash_assists=_int(row, "flash_assists"),
                utility_damage=_int(row, "utility_damage"),
                flashes_thrown=_int(row, "flashes_thrown"),
                enemies_flashed=_int(row, "enemies_flashed"),
                flash_duration_dealt=_float(row, "flash_duration_dealt"),
                clutches_played=_int(row, "clutches_played"),
                clutches_won=_int(row, "clutches_won"),
                multi_kill_rounds=sum(_int(row, f"multikill_{k}k") for k in (2, 3, 4, 5)),
            )
        )
    return ParsedDemo(parser_version=parser_version, map_name=map_name, rounds_played=rounds_played, players=players)


def parse_demo_file(path: Path) -> ParsedDemo:
    """Parse a .dem with awpy. Raises DemoParseError with a readable message on failure."""
    try:
        import awpy
        from awpy import Demo
    except ImportError as exc:  # pragma: no cover - depends on deployment
        raise DemoParseError("Demo parsing needs the 'awpy' package (Python >= 3.11). Install requirements.txt.") from exc

    try:
        demo = Demo(str(path))
        stats = demo.stats
        rounds = demo.rounds
        non_knife = rounds.filter(~rounds["is_knife_round"]) if "is_knife_round" in rounds.columns else rounds
        sides: dict[str, str] = {}
        try:
            for r in demo.players.to_dicts():
                if r.get("steamid"):
                    sides[str(int(r["steamid"]))] = str(r.get("side") or "")[:8] or None
        except Exception:
            sides = {}
        header = demo.header or {}
        map_name = (header.get("map_name") or None) if isinstance(header, dict) else None
        return rows_to_parsed(
            stats.to_dicts(),
            parser_version=f"awpy-{getattr(awpy, '__version__', 'unknown')}",
            map_name=map_name,
            rounds_played=non_knife.height,
            sides=sides,
        )
    except DemoParseError:
        raise
    except Exception as exc:
        raise DemoParseError(f"Could not parse demo: {type(exc).__name__}: {str(exc)[:300]}") from exc
