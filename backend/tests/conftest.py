from __future__ import annotations

import pytest

from app.providers.cswatch import CSWatchProvider
from app.services import auth_service, refresh_coordinator


@pytest.fixture(autouse=True)
def _legacy_open_signup(monkeypatch):
    """Existing suites exercise the open signup flow; invite-only (the hosted default) is
    covered explicitly in test_signup_policy.py, which overrides this."""
    monkeypatch.setenv("STACKFORGE_SIGNUP_MODE", "open")


@pytest.fixture(autouse=True)
def _reset_in_memory_runtime_state():
    """Ensures per-test isolation for global in-memory throttling and rate-limit state."""
    auth_service._LOGIN_ATTEMPTS.clear()
    auth_service._ENDPOINT_RATE_BUCKETS.clear()
    refresh_coordinator._last_call_at.clear()
    refresh_coordinator._provider_windows.clear()
    refresh_coordinator._in_flight.clear()
    CSWatchProvider._request_timestamps.clear()
    yield
    auth_service._LOGIN_ATTEMPTS.clear()
    auth_service._ENDPOINT_RATE_BUCKETS.clear()
    refresh_coordinator._last_call_at.clear()
    refresh_coordinator._provider_windows.clear()
    refresh_coordinator._in_flight.clear()
    CSWatchProvider._request_timestamps.clear()
