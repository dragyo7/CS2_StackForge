from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone
import json
import logging
import os
import threading
import time

logger = logging.getLogger("stackforge.telemetry")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _sanitize_path(raw_path: str) -> str:
    """Strip query parameters and normalize empty paths for safe telemetry aggregation."""
    clean = (raw_path or "/").split("?", 1)[0].strip() or "/"
    return clean[:120]


class TelemetryRegistry:
    """
    Lightweight process-local observability tracker for latency, request outcomes,
    auth failures, rate-limit throttling, unhandled errors, and matchmaking events.
    Never logs authorization tokens, cookies, credentials, or raw request payloads.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = datetime.now(timezone.utc)
        self.total_requests = 0
        self.status_buckets: Counter[str] = Counter()
        self.auth_failures = 0
        self.rate_limited_hits = 0
        self.server_errors = 0
        self.matchmaking_generations = 0
        self.matchmaking_regenerations = 0
        self.latencies_ms: deque[float] = deque(maxlen=500)
        self.route_counts: Counter[str] = Counter()
        self.recent_errors: deque[dict[str, str | int]] = deque(maxlen=25)

    def reset_for_tests(self) -> None:
        with self._lock:
            self.started_at = datetime.now(timezone.utc)
            self.total_requests = 0
            self.status_buckets.clear()
            self.auth_failures = 0
            self.rate_limited_hits = 0
            self.server_errors = 0
            self.matchmaking_generations = 0
            self.matchmaking_regenerations = 0
            self.latencies_ms.clear()
            self.route_counts.clear()
            self.recent_errors.clear()

    def record_http_request(
        self,
        *,
        request_id: str,
        method: str,
        route_path: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        safe_path = _sanitize_path(route_path)
        rounded_ms = round(max(0.0, float(duration_ms)), 2)
        bucket = f"{status_code // 100}xx"

        with self._lock:
            self.total_requests += 1
            self.status_buckets[bucket] += 1
            self.latencies_ms.append(rounded_ms)
            route_key = f"{method.upper()} {safe_path}"
            if route_key in self.route_counts or len(self.route_counts) < 256:
                self.route_counts[route_key] += 1
            else:
                self.route_counts[f"{method.upper()} [other]"] += 1

            if status_code in (401, 403):
                self.auth_failures += 1
            elif status_code == 429:
                self.rate_limited_hits += 1
            elif status_code >= 500:
                self.server_errors += 1
                self.recent_errors.append(
                    {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "request_id": request_id,
                        "method": method.upper(),
                        "path": safe_path,
                        "status_code": status_code,
                    }
                )

            if safe_path.endswith("/generate") and status_code < 400:
                self.matchmaking_generations += 1
            elif safe_path.endswith("/regenerate") and status_code < 400:
                self.matchmaking_regenerations += 1

        if os.getenv("STACKFORGE_STRUCTURED_LOGS", "1") != "0" and "pytest" not in os.sys.modules:
            log_payload = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "level": "ERROR" if status_code >= 500 else "WARN" if status_code in (401, 403, 429) else "INFO",
                "event": "http_request",
                "request_id": request_id,
                "method": method.upper(),
                "path": safe_path,
                "status": status_code,
                "duration_ms": rounded_ms,
            }
            logger.info(json.dumps(log_payload, separators=(",", ":")))

    def snapshot(self) -> dict:
        with self._lock:
            samples = sorted(self.latencies_ms)
            uptime_seconds = round(
                max(0.0, (datetime.now(timezone.utc) - self.started_at).total_seconds()),
                1,
            )
            if samples:
                p50 = samples[int(0.50 * (len(samples) - 1))]
                p95 = samples[int(0.95 * (len(samples) - 1))]
                max_ms = samples[-1]
            else:
                p50 = 0.0
                p95 = 0.0
                max_ms = 0.0

            return {
                "started_at": self.started_at.isoformat(),
                "uptime_seconds": uptime_seconds,
                "total_requests": self.total_requests,
                "status_buckets": dict(self.status_buckets),
                "auth_failures": self.auth_failures,
                "rate_limited_hits": self.rate_limited_hits,
                "server_errors": self.server_errors,
                "matchmaking_generations": self.matchmaking_generations,
                "matchmaking_regenerations": self.matchmaking_regenerations,
                "latency_ms": {
                    "sample_count": len(samples),
                    "p50": p50,
                    "p95": p95,
                    "max": max_ms,
                },
                "top_routes": [
                    {"route": route, "count": count}
                    for route, count in self.route_counts.most_common(10)
                ],
                "recent_server_errors": list(self.recent_errors),
            }


telemetry_registry = TelemetryRegistry()


def monotonic_ms() -> float:
    return time.perf_counter() * 1000.0


def get_telemetry_snapshot() -> dict:
    return telemetry_registry.snapshot()
