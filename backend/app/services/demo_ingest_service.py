"""Demo ingestion: store uploaded .dem files, parse them, link players, roll up per-player stats.

Complements ``demo_service`` (which validates and analyses a demo on demand without storing it):
this module keeps raw demos and their per-player scoreboard rows so stats accumulate over time.
Parsing runs in ``demo_service``'s isolated single-worker process pool with a timeout, so a
malformed demo or a parser crash can never take down the API process.

Flow
1. ``store_upload`` streams the upload to disk (size-capped), hashes it and creates a PENDING
   ``DemoUpload``. Duplicate files (same SHA-256) are rejected.
2. ``parse_demo_job`` (run as a background task) parses it with awpy, writes one
   ``DemoPlayerStat`` per human player, links rows to community players by SteamID64, and
   refreshes each linked player's rolling demo snapshot.
3. ``refresh_demo_rollup`` aggregates a player's last ``ROLLUP_DEMOS`` parsed demos into a
   ``PlayerStatSnapshot(provider="community_demo", scope="demo_rolling")``. The balancer prefers
   these first-party numbers over third-party ones wherever both exist.
"""

from __future__ import annotations

import bz2
import hashlib
import hmac
import logging
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CommunityPlayer, DemoPlayerStat, DemoUpload, Player, PlayerStatSnapshot
from app.services import demo_service
from app.services.demo_parser import DemoParseError, ParsedDemo, parse_demo_file

logger = logging.getLogger("stackforge.demos")

ROLLUP_DEMOS = 10
DEMO_PROVIDER = "community_demo"
DEMO_SCOPE = "demo_rolling"
_CHUNK = 1024 * 1024


def demo_dir() -> Path:
    raw = (os.getenv("STACKFORGE_DEMO_DIR") or "").strip()
    path = Path(raw) if raw else Path(__file__).resolve().parents[2] / "demos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def max_demo_bytes() -> int:
    default_mb = demo_service.MAX_DEMO_BYTES // (1024 * 1024)
    try:
        mb = int((os.getenv("STACKFORGE_MAX_DEMO_MB") or str(default_mb)).strip())
    except ValueError:
        mb = default_mb
    return max(1, mb) * 1024 * 1024


def parse_timeout_seconds() -> float:
    try:
        return max(10.0, float(os.getenv("STACKFORGE_DEMO_PARSE_TIMEOUT") or "180"))
    except ValueError:
        return 180.0


def verify_upload_token(provided: str | None) -> None:
    """Shared-secret check for server-to-server uploads (MatchZy sends no auth of its own)."""
    expected = (os.getenv("STACKFORGE_DEMO_UPLOAD_TOKEN") or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Automatic demo upload is disabled (STACKFORGE_DEMO_UPLOAD_TOKEN not set).")
    if not provided or not hmac.compare_digest(provided.strip().encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid demo upload token.")


def _extract_dem(raw_path: Path, filename: str) -> tuple[Path, str]:
    """Unwrap .zip (single .dem) or .dem.bz2 uploads; return (dem_path, dem_name)."""
    lower = filename.lower()
    if lower.endswith(".bz2"):
        out = raw_path.with_suffix(".dem")
        total = 0
        limit = demo_service.MAX_DECOMPRESSED_DEMO_BYTES
        try:
            with bz2.open(raw_path, "rb") as src, open(out, "wb") as dst:
                while chunk := src.read(_CHUNK):
                    total += len(chunk)
                    if total > limit:
                        raise HTTPException(status_code=413, detail="Decompressed demo is too large.")
                    dst.write(chunk)
        except (OSError, EOFError) as exc:
            out.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="Uploaded .bz2 is not a valid compressed demo.") from exc
        except HTTPException:
            out.unlink(missing_ok=True)
            raise
        finally:
            raw_path.unlink(missing_ok=True)
        return out, Path(filename[: -len(".bz2")]).name
    if not lower.endswith(".zip"):
        return raw_path, filename
    try:
        with zipfile.ZipFile(raw_path) as zf:
            dems = [n for n in zf.namelist() if n.lower().endswith(".dem") and not n.startswith("__MACOSX")]
            if len(dems) != 1:
                raise HTTPException(status_code=422, detail="Zip must contain exactly one .dem file.")
            info = zf.getinfo(dems[0])
            if info.file_size > demo_service.MAX_DECOMPRESSED_DEMO_BYTES:
                raise HTTPException(status_code=413, detail="Demo inside zip is too large.")
            out = raw_path.with_suffix(".dem")
            with zf.open(info) as src, open(out, "wb") as dst:
                while chunk := src.read(_CHUNK):
                    dst.write(chunk)
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=422, detail="Uploaded .zip is not a valid archive.") from exc
    finally:
        raw_path.unlink(missing_ok=True)
    return out, Path(dems[0]).name


def _check_source2(dem_path: Path) -> None:
    with open(dem_path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(demo_service.SOURCE1_MAGIC):
        dem_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="This is a CS:GO (Source 1) demo. Upload a CS2 demo.")
    if not head.startswith(demo_service.SOURCE2_MAGIC):
        dem_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="Not a CS2 demo (missing PBDEMS2 header).")


async def _stream_to_disk(chunks, dest: Path) -> tuple[int, str]:
    limit = max_demo_bytes()
    total = 0
    digest = hashlib.sha256()
    with open(dest, "wb") as fh:
        async for chunk in chunks:
            total += len(chunk)
            if total > limit:
                fh.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail=f"Demo too large (max {limit // (1024 * 1024)} MB).")
            digest.update(chunk)
            fh.write(chunk)
    return total, digest.hexdigest()


async def _iter_upload(file: UploadFile):
    while chunk := await file.read(_CHUNK):
        yield chunk


async def store_upload(
    db: Session,
    community_id: str,
    *,
    filename: str,
    chunks,
    source: str,
    uploaded_by: str,
    room_id: str | None = None,
    external_match_id: str | None = None,
) -> DemoUpload:
    clean_name = Path(filename or "upload.dem").name[:255]
    if not clean_name.lower().endswith((".dem", ".zip", ".dem.bz2")):
        raise HTTPException(status_code=422, detail="Upload a CS2 .dem file (or .dem.bz2, or a .zip containing one).")
    tmp = demo_dir() / f"incoming-{os.urandom(8).hex()}{Path(clean_name).suffix.lower()}"
    size, sha = await _stream_to_disk(chunks, tmp)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    dem_path, dem_name = _extract_dem(tmp, clean_name)
    _check_source2(dem_path)
    if dem_path != tmp:  # hash the actual demo, not the zip wrapper
        digest = hashlib.sha256()
        with open(dem_path, "rb") as fh:
            while chunk := fh.read(_CHUNK):
                digest.update(chunk)
        sha, size = digest.hexdigest(), dem_path.stat().st_size

    dup = db.scalar(select(DemoUpload).where(DemoUpload.community_id == community_id, DemoUpload.sha256 == sha))
    if dup:
        dem_path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail=f"This demo was already uploaded (id {dup.id}).")

    final = demo_dir() / f"{sha[:16]}.dem"
    dem_path.replace(final)
    upload = DemoUpload(
        community_id=community_id,
        room_id=room_id,
        source=source,
        external_match_id=(external_match_id or None),
        original_filename=dem_name,
        sha256=sha,
        size_bytes=size,
        storage_path=str(final),
        status="PENDING",
        uploaded_by=uploaded_by[:120],
    )
    db.add(upload)
    db.commit()
    db.refresh(upload)
    return upload


async def store_upload_file(db: Session, community_id: str, file: UploadFile, **kwargs) -> DemoUpload:
    return await store_upload(db, community_id, filename=file.filename or "upload.dem", chunks=_iter_upload(file), **kwargs)


async def store_raw_body(db: Session, community_id: str, body_stream, filename: str, **kwargs) -> DemoUpload:
    return await store_upload(db, community_id, filename=filename, chunks=body_stream, **kwargs)


def apply_parsed(db: Session, upload: DemoUpload, parsed: ParsedDemo) -> list[str]:
    """Replace the demo's player rows with parsed rows. Returns linked community_player ids."""
    for old in list(upload.player_stats):
        db.delete(old)
    db.flush()

    sids = [p.steam_id64 for p in parsed.players if p.steam_id64]
    players_by_sid = {
        p.steam_id64: p for p in db.scalars(select(Player).where(Player.steam_id64.in_(sids))).all()
    } if sids else {}
    cps_by_player = {
        cp.player_id: cp
        for cp in db.scalars(
            select(CommunityPlayer).where(
                CommunityPlayer.community_id == upload.community_id,
                CommunityPlayer.player_id.in_([p.id for p in players_by_sid.values()]),
            )
        ).all()
    } if players_by_sid else {}

    linked: list[str] = []
    for line in parsed.players:
        player = players_by_sid.get(line.steam_id64)
        cp = cps_by_player.get(player.id) if player else None
        if cp:
            linked.append(cp.id)
        db.add(
            DemoPlayerStat(
                demo_id=upload.id,
                community_player_id=cp.id if cp else None,
                player_id=player.id if player else None,
                steam_id64=line.steam_id64,
                name=line.name,
                team_side=line.team_side,
                rounds_played=line.rounds_played,
                kills=line.kills,
                deaths=line.deaths,
                assists=line.assists,
                adr=line.adr,
                kast=line.kast,
                headshot_pct=line.headshot_pct,
                opening_kills=line.opening_kills,
                opening_deaths=line.opening_deaths,
                traded_deaths=line.traded_deaths,
                flash_assists=line.flash_assists,
                utility_damage=line.utility_damage,
                flashes_thrown=line.flashes_thrown,
                enemies_flashed=line.enemies_flashed,
                flash_duration_dealt=line.flash_duration_dealt,
                clutches_played=line.clutches_played,
                clutches_won=line.clutches_won,
                multi_kill_rounds=line.multi_kill_rounds,
            )
        )
    upload.status = "PARSED"
    upload.error = None
    upload.parser_version = parsed.parser_version
    upload.map_name = parsed.map_name
    upload.rounds_played = parsed.rounds_played
    upload.parsed_at = datetime.now(timezone.utc)
    db.flush()
    for player in players_by_sid.values():
        refresh_demo_rollup(db, player.id)
    db.commit()
    return linked


def _safe_div(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


def refresh_demo_rollup(db: Session, player_id: str) -> PlayerStatSnapshot | None:
    rows = db.execute(
        select(DemoPlayerStat)
        .join(DemoUpload, DemoUpload.id == DemoPlayerStat.demo_id)
        .where(DemoPlayerStat.player_id == player_id, DemoUpload.status == "PARSED")
        .order_by(DemoUpload.created_at.desc())
        .limit(ROLLUP_DEMOS)
    ).scalars().all()
    existing = db.scalar(
        select(PlayerStatSnapshot).where(
            PlayerStatSnapshot.player_id == player_id,
            PlayerStatSnapshot.provider == DEMO_PROVIDER,
            PlayerStatSnapshot.scope == DEMO_SCOPE,
        )
    )
    if not rows:
        if existing:
            db.delete(existing)
        return None

    rounds = sum(r.rounds_played for r in rows)
    kills = sum(r.kills for r in rows)
    deaths = sum(r.deaths for r in rows)
    openings = sum(r.opening_kills + r.opening_deaths for r in rows)
    clutches = sum(r.clutches_played for r in rows)

    def weighted(attr: str, weight_attr: str = "rounds_played") -> float | None:
        pairs = [(getattr(r, attr), getattr(r, weight_attr)) for r in rows if getattr(r, attr) is not None]
        w = sum(wt for _, wt in pairs)
        return round(sum(v * wt for v, wt in pairs) / w, 3) if w else None

    snap = existing or PlayerStatSnapshot(player_id=player_id, provider=DEMO_PROVIDER, scope=DEMO_SCOPE)
    snap.game_mode = "StackForge demos"
    snap.sample_size = len(rows)
    snap.matches_played = len(rows)
    snap.adr = weighted("adr")
    snap.kast = weighted("kast")
    snap.hs_pct = weighted("headshot_pct", "kills")
    snap.kd_ratio = _safe_div(kills, deaths) if deaths else (float(kills) if kills else None)
    snap.opening_duel_pct = round(100.0 * sum(r.opening_kills for r in rows) / openings, 2) if openings else None
    snap.traded_deaths_pct = round(100.0 * sum(r.traded_deaths for r in rows) / deaths, 2) if deaths else None
    snap.utility_damage_per_round = _safe_div(sum(r.utility_damage for r in rows), rounds)
    snap.flash_assists_per_round = _safe_div(sum(r.flash_assists for r in rows), rounds)
    snap.enemies_flashed_per_round = _safe_div(sum(r.enemies_flashed for r in rows), rounds)
    snap.clutch_win_pct = round(100.0 * sum(r.clutches_won for r in rows) / clutches, 2) if clutches else None
    snap.multi_kill_rate = _safe_div(sum(r.multi_kill_rounds for r in rows), rounds)
    snap.freshness = "CURRENT"
    snap.is_sample_demo = False
    snap.captured_at = datetime.now(timezone.utc)
    if existing is None:
        db.add(snap)
    return snap


def _parse_isolated(path: Path) -> ParsedDemo:
    """Parse in demo_service's single-worker process pool with a timeout (crash/memory isolation)."""
    from concurrent.futures import TimeoutError as FutureTimeout
    from concurrent.futures.process import BrokenProcessPool

    future = demo_service._get_executor().submit(parse_demo_file, path)
    try:
        return future.result(timeout=parse_timeout_seconds())
    except FutureTimeout as exc:
        demo_service._reset_executor()
        raise DemoParseError(f"Demo parsing timed out after {parse_timeout_seconds():.0f}s.") from exc
    except BrokenProcessPool as exc:
        demo_service._reset_executor()
        raise DemoParseError("Demo parser worker crashed (possibly out of memory); pool reset.") from exc


def run_parser(path: Path) -> ParsedDemo:
    """Production parser entry point (tests replace this with a fake)."""
    return _parse_isolated(path)


def parse_demo_job(session_factory, demo_id: str, parser=None) -> None:
    """Background job: parse a stored demo and persist results. Never raises."""
    with session_factory() as db:
        upload = db.get(DemoUpload, demo_id)
        if upload is None:
            return
        if not upload.storage_path or not Path(upload.storage_path).is_file():
            upload.status = "FAILED"
            upload.error = "Raw demo file is no longer on disk (ephemeral storage?). Upload it again."
            db.commit()
            return
        upload.status = "PARSING"
        db.commit()
        try:
            parsed = (parser or run_parser)(Path(upload.storage_path))
            apply_parsed(db, upload, parsed)
            logger.info("Parsed demo %s: %d players", demo_id, len(parsed.players))
        except DemoParseError as exc:
            db.rollback()
            upload = db.get(DemoUpload, demo_id)
            upload.status = "FAILED"
            upload.error = str(exc)[:500]
            db.commit()
        except Exception as exc:  # unexpected: keep the record and surface the error
            logger.exception("Demo parse crashed for %s", demo_id)
            db.rollback()
            upload = db.get(DemoUpload, demo_id)
            upload.status = "FAILED"
            upload.error = f"Unexpected error: {type(exc).__name__}"[:500]
            db.commit()


def delete_demo(db: Session, upload: DemoUpload) -> None:
    affected = {r.player_id for r in upload.player_stats if r.player_id}
    if upload.storage_path:
        Path(upload.storage_path).unlink(missing_ok=True)
    db.delete(upload)
    db.flush()
    for pid in affected:
        refresh_demo_rollup(db, pid)
    db.commit()


def to_demo_out(upload: DemoUpload, include_players: bool = False) -> dict:
    out = {
        "id": upload.id,
        "room_id": upload.room_id,
        "source": upload.source,
        "external_match_id": upload.external_match_id,
        "original_filename": upload.original_filename,
        "size_bytes": upload.size_bytes,
        "status": upload.status,
        "error": upload.error,
        "parser_version": upload.parser_version,
        "map_name": upload.map_name,
        "rounds_played": upload.rounds_played,
        "uploaded_by": upload.uploaded_by,
        "created_at": upload.created_at,
        "parsed_at": upload.parsed_at,
        "raw_file_available": bool(upload.storage_path and Path(upload.storage_path).is_file()),
    }
    if include_players:
        out["players"] = [
            {
                "community_player_id": r.community_player_id,
                "steam_id64": r.steam_id64,
                "name": r.name,
                "team_side": r.team_side,
                "rounds_played": r.rounds_played,
                "kills": r.kills,
                "deaths": r.deaths,
                "assists": r.assists,
                "adr": r.adr,
                "kast": r.kast,
                "headshot_pct": r.headshot_pct,
                "opening_kills": r.opening_kills,
                "opening_deaths": r.opening_deaths,
                "traded_deaths": r.traded_deaths,
                "untraded_deaths": max(0, r.deaths - r.traded_deaths),
                "flash_assists": r.flash_assists,
                "utility_damage": r.utility_damage,
                "enemies_flashed": r.enemies_flashed,
                "clutches_won": r.clutches_won,
                "clutches_played": r.clutches_played,
            }
            for r in upload.player_stats
        ]
    return out

