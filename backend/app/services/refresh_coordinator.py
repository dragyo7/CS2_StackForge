from __future__ import annotations

import asyncio
import random
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

# Provider-specific freshness TTLs (seconds) for manual non-forced refreshes
PROVIDER_TTLS: dict[str, int] = {
    "steam": 900,      # 15 minutes
    "leetify": 1800,   # 30 minutes
    "faceit": 1800,    # 30 minutes
    "cswatch": 3600,   # 60 minutes
}

AUTO_STALE_SECONDS = 24 * 3600  # 24 hours for startup / 24h cycle / login refresh

# Minimum spacing between uncached upstream HTTP calls per provider
PROVIDER_MIN_INTERVAL: dict[str, float] = {
    "steam": 0.15,
    "leetify": 0.30,
    "faceit": 0.20,
    "cswatch": 2.40,  # <= 25 req/min sustained cap (small bursts <=6 use 0.18s)
}

_last_call_at: dict[str, float] = {}
_provider_windows: dict[str, deque[float]] = defaultdict(deque)
_in_flight: dict[tuple[str, str], asyncio.Future] = {}


def normalize_v2_status(raw: str | None) -> str:
    if not raw:
        return "UNAVAILABLE"
    up = raw.upper()
    if up in ("OK", "FLAGGED"):
        return "SUCCESS"
    if up in (
        "SUCCESS",
        "PARTIAL",
        "PRIVATE",
        "NOT_LINKED",
        "NOT_CONFIGURED",
        "RATE_LIMITED",
        "NOT_FOUND",
        "UNAVAILABLE",
        "FAILED",
    ):
        return up
    if up in ("UNKNOWN", "STALE"):
        return "UNAVAILABLE"
    return "UNAVAILABLE"


def is_retry_eligible_status(status: str | None) -> bool:
    norm = normalize_v2_status(status)
    return norm in ("RATE_LIMITED", "UNAVAILABLE", "FAILED", "PARTIAL")


def freshness_for_timestamp(fetched_at: datetime | None, provider_key: str) -> str:
    if fetched_at is None:
        return "UNKNOWN"
    dt = fetched_at if fetched_at.tzinfo is not None else fetched_at.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - dt).total_seconds()
    ttl = PROVIDER_TTLS.get(provider_key, 900)
    if age < ttl:
        return "FRESH"
    if age < AUTO_STALE_SECONDS:
        return "AGING"
    return "STALE"


def is_provider_fresh(fetched_at: datetime | None, provider_key: str, max_age_seconds: int | None = None) -> bool:
    if fetched_at is None:
        return False
    dt = fetched_at if fetched_at.tzinfo is not None else fetched_at.replace(tzinfo=timezone.utc)
    ttl = max_age_seconds if max_age_seconds is not None else PROVIDER_TTLS.get(provider_key, 900)
    return (datetime.now(timezone.utc) - dt).total_seconds() < ttl


async def throttle_provider(provider_key: str, jitter: bool = True) -> None:
    """
    Lock-free slot-reserving async pacing limiter per provider.
    Reserves the next dispatch timestamp atomically on the event loop before sleeping outside
    any lock, avoiding head-of-line lock starvation while keeping CSWatch <= 25 req/60s.
    """
    now = time.monotonic()
    if provider_key not in _last_call_at:
        _provider_windows.pop(provider_key, None)

    window = _provider_windows[provider_key]
    while window and (now - window[0]) > 60.0:
        window.popleft()

    if provider_key == "cswatch":
        min_gap = 0.18 if len(window) < 6 else PROVIDER_MIN_INTERVAL["cswatch"]
    else:
        min_gap = PROVIDER_MIN_INTERVAL.get(provider_key, 0.2)

    prev = _last_call_at.get(provider_key, 0.0)
    target = max(now, prev + min_gap)
    if jitter and target > now:
        target += random.uniform(0.02, 0.08)

    _last_call_at[provider_key] = target
    window.append(target)

    wait_for = target - now
    if wait_for > 0:
        await asyncio.sleep(wait_for)


async def run_single_flight(
    key: tuple[str, str],
    coro_factory: Callable[[], Awaitable[Any]],
) -> tuple[Any, bool]:
    """
    Single-flight request deduplication.
    Returns (result, deduplicated_hit).
    """
    existing = _in_flight.get(key)
    if existing is not None and not existing.done():
        res = await existing
        return res, True

    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _in_flight[key] = fut
    try:
        res = await coro_factory()
        if not fut.done():
            fut.set_result(res)
        return res, False
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        if _in_flight.get(key) is fut:
            _in_flight.pop(key, None)
