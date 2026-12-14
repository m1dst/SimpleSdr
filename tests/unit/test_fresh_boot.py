"""Caches must not treat "never" as "just now" when the machine booted moments ago
(time.monotonic() counts from boot, so it can be smaller than a TTL)."""
import time

import pytest

from simplesdr import status_probe
from simplesdr.status_probe import ReceiverState, WsSnapshot


@pytest.mark.parametrize("ttl, stamp", [
    (status_probe.STATUS_TTL, ReceiverState().checked_at),
    (status_probe.WS_SNAPSHOT_TTL, WsSnapshot().taken_at),
])
def test_initial_timestamps_are_always_stale(monkeypatch, ttl, stamp):
    monkeypatch.setattr(time, "monotonic", lambda: 5.0)  # 5 s after boot
    assert time.monotonic() - stamp >= ttl
