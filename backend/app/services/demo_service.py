from __future__ import annotations

import asyncio
import bz2
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from fastapi import HTTPException

MAX_DEMO_BYTES = 250 * 1024 * 1024
MAX_DECOMPRESSED_DEMO_BYTES = 350 * 1024 * 1024
DEMO_PARSE_TIMEOUT_SECONDS = 30.0
SOURCE2_MAGIC = b"PBDEMS2"
SOURCE1_MAGIC = b"HL2DEMO"

_EXECUTOR_LOCK = threading.Lock()
_DEMO_EXECUTOR: ProcessPoolExecutor | None = None


def _get_executor() -> ProcessPoolExecutor:
    global _DEMO_EXECUTOR
    with _EXECUTOR_LOCK:
        if _DEMO_EXECUTOR is None:
            _DEMO_EXECUTOR = ProcessPoolExecutor(max_workers=1)
        return _DEMO_EXECUTOR


def _reset_executor() -> None:
    global _DEMO_EXECUTOR
    with _EXECUTOR_LOCK:
        if _DEMO_EXECUTOR is not None:
            try:
                _DEMO_EXECUTOR.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            _DEMO_EXECUTOR = None


def _installed_demo_parser() -> str | None:
    # Prefer demoparser2 when installed; otherwise fall back to awpy (shipped in requirements.txt).
    if importlib.util.find_spec("demoparser2") is not None:
        return "demoparser2"
    if importlib.util.find_spec("awpy") is not None:
        return "awpy"
    return None


def _decompress_bz2_bounded(raw_bytes: bytes, max_bytes: int = MAX_DECOMPRESSED_DEMO_BYTES) -> bytes:
    decomp = bz2.BZ2Decompressor()
    out = bytearray()
    chunk_size = 1024 * 1024
    for offset in range(0, len(raw_bytes), chunk_size):
        chunk = raw_bytes[offset : offset + chunk_size]
        try:
            part = decomp.decompress(chunk, max_length=max_bytes - len(out) + 1)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Corrupt or invalid .dem.bz2 archive: {exc}") from exc
        out.extend(part)
        if len(out) > max_bytes:
            raise HTTPException(status_code=413, detail="Decompressed demo exceeds 350 MB safety limit.")
    if not decomp.eof:
        raise HTTPException(status_code=422, detail="Truncated .dem.bz2 stream.")
    return bytes(out)


def validate_demo_upload(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    """
    Validates CS2 replay uploads before any parsing:
    - Sanitizes filename (no directory traversal)
    - Enforces extension (.dem / .dem.bz2) and byte size limits
    - Decompresses .dem.bz2 safely with bomb protection
    - Verifies Source 2 magic header (PBDEMS2) and computes SHA-256
    """
    safe_name = Path((filename or "").replace("\\", "/")).name
    if not safe_name or safe_name in (".", "..") or ".." in (filename or ""):
        raise HTTPException(status_code=422, detail="Invalid demo filename.")
    lower = safe_name.lower()
    if not (lower.endswith(".dem") or lower.endswith(".dem.bz2")):
        raise HTTPException(status_code=422, detail="Unsupported replay format. Upload a .dem or .dem.bz2 file.")
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded demo file is empty.")
    if len(raw_bytes) > MAX_DEMO_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded demo exceeds the 250 MB size limit.")

    compressed = lower.endswith(".dem.bz2")
    demo_bytes = _decompress_bz2_bounded(raw_bytes) if compressed else raw_bytes
    if len(demo_bytes) < 16:
        raise HTTPException(status_code=422, detail="Demo file is too small to contain a valid CS2 header.")

    magic = demo_bytes[:7]
    if magic == SOURCE1_MAGIC:
        raise HTTPException(
            status_code=422,
            detail="Legacy Source 1 (CS:GO HL2DEMO) replay detected. StackForge only analyzes CS2 Source 2 (PBDEMS2) demos.",
        )
    if magic != SOURCE2_MAGIC:
        raise HTTPException(
            status_code=422,
            detail="Invalid CS2 replay header. Expected Source 2 PBDEMS2 magic bytes.",
        )

    sha256 = hashlib.sha256(demo_bytes).hexdigest()
    return {
        "filename": safe_name,
        "compressed_bz2": compressed,
        "upload_bytes": len(raw_bytes),
        "decompressed_bytes": len(demo_bytes),
        "header": "PBDEMS2",
        "sha256": sha256,
        "demo_bytes": demo_bytes,
    }


def _with_closed_temp_demo(demo_bytes: bytes, callback: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """
    Writes demo bytes using mkstemp, closes the OS descriptor BEFORE invoking any parser
    (avoiding Windows PermissionError from open NamedTemporaryFile handles), and always unlinks cleanly.
    """
    fd, tmp_path = tempfile.mkstemp(prefix="stackforge_demo_", suffix=".dem")
    try:
        try:
            os.write(fd, demo_bytes)
        finally:
            os.close(fd)
        return callback(tmp_path)
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass


def _parse_with_demoparser2_path(tmp_path: str) -> dict[str, Any]:
    from demoparser2 import DemoParser  # type: ignore[import-not-found]

    parser = DemoParser(tmp_path)
    header = parser.parse_header() or {}
    df = parser.parse_ticks(
        ["kills_total", "deaths_total", "assists_total", "damage_total", "headshot_kills_total", "name", "steamid"]
    )
    players: list[dict[str, Any]] = []
    if df is not None and len(df) > 0:
        latest = df.sort_values("tick").groupby("steamid", as_index=False).last()
        for _, row in latest.iterrows():
            sid = str(row.get("steamid") or "")
            if not sid or sid == "0":
                continue
            kills = int(row.get("kills_total") or 0)
            deaths = int(row.get("deaths_total") or 0)
            assists = int(row.get("assists_total") or 0)
            hs_kills = int(row.get("headshot_kills_total") or 0)
            players.append(
                {
                    "steam_id64": sid,
                    "name": str(row.get("name") or sid),
                    "kills": kills,
                    "deaths": deaths,
                    "assists": assists,
                    "hs_pct": round((hs_kills / kills) * 100.0, 1) if kills > 0 else None,
                }
            )
    return {
        "parser": "demoparser2",
        "map_name": header.get("map_name"),
        "players": players,
    }


def _run_demoparser2_in_worker(demo_bytes: bytes) -> dict[str, Any]:
    """Isolated worker entrypoint executed in ProcessPoolExecutor when demoparser2 is installed."""
    return _with_closed_temp_demo(demo_bytes, _parse_with_demoparser2_path)


def _parse_with_awpy_path(tmp_path: str) -> dict[str, Any]:
    from app.services.demo_parser import parse_demo_file

    parsed = parse_demo_file(Path(tmp_path))
    return {
        "parser": parsed.parser_version,
        "map_name": parsed.map_name,
        "rounds_played": parsed.rounds_played,
        "players": [
            {
                "steam_id64": p.steam_id64,
                "name": p.name,
                "kills": p.kills,
                "deaths": p.deaths,
                "assists": p.assists,
                "hs_pct": p.headshot_pct,
                "adr": p.adr,
                "kast": p.kast,
            }
            for p in parsed.players
        ],
    }


def _run_awpy_in_worker(demo_bytes: bytes) -> dict[str, Any]:
    """Isolated worker entrypoint for the awpy fallback parser."""
    return _with_closed_temp_demo(demo_bytes, _parse_with_awpy_path)


async def analyze_demo_upload(
    filename: str,
    raw_bytes: bytes,
    *,
    parser_fn: Callable[[bytes], dict[str, Any]] | None = None,
    timeout_seconds: float = DEMO_PARSE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """
    Validates a CS2 .dem/.dem.bz2 file and parses it in an isolated worker if `demoparser2`
    or test `parser_fn` is available. Never fabricates match stats when no parser binary is installed.
    """
    meta = validate_demo_upload(filename, raw_bytes)
    demo_bytes = meta.pop("demo_bytes")

    if parser_fn is not None:
        parsed = parser_fn(demo_bytes)
        return {
            "status": "ANALYZED",
            "validation": meta,
            "parser_used": parsed.get("parser", "custom"),
            "map_name": parsed.get("map_name"),
            "players": parsed.get("players", []),
        }

    installed = _installed_demo_parser()
    if installed in ("demoparser2", "awpy"):
        worker = _run_demoparser2_in_worker if installed == "demoparser2" else _run_awpy_in_worker
        loop = asyncio.get_running_loop()
        try:
            parsed = await asyncio.wait_for(
                loop.run_in_executor(_get_executor(), worker, demo_bytes),
                timeout=timeout_seconds,
            )
        except TimeoutError as exc:
            _reset_executor()
            raise HTTPException(
                status_code=504,
                detail=f"Demo parsing timed out after {timeout_seconds:.0f}s inside isolated worker.",
            ) from exc
        except BrokenProcessPool as exc:
            _reset_executor()
            raise HTTPException(
                status_code=500,
                detail="Demo parser worker crashed unexpectedly; pool reset safely.",
            ) from exc
        except Exception as exc:  # parser rejected the file (corrupt/truncated demo)
            raise HTTPException(status_code=422, detail=f"Demo could not be parsed: {str(exc)[:300]}") from exc
        return {
            "status": "ANALYZED",
            "validation": meta,
            "parser_used": parsed.get("parser", installed),
            "map_name": parsed.get("map_name"),
            "players": parsed.get("players", []),
        }

    return {
        "status": "PARSER_NOT_INSTALLED",
        "validation": meta,
        "parser_used": None,
        "recommended_parser": "awpy",
        "message": (
            "Demo upload passed Source 2 (PBDEMS2) validation and SHA-256 verification, but no demo "
            "parser is installed. Install requirements.txt (includes awpy) to extract scoreboards."
        ),
        "players": [],
    }
