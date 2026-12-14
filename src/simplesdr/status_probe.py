"""Receiver reachability and the no-data-dir fallback (research R1/R2 fallbacks, data-model.md Receiver state)."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import aiohttp

from .catalog import Bookmark, Profile, merge_bookmarks
from .config import Config
from .owrx_client import OwrxConnection, ReceiverError

log = logging.getLogger(__name__)

STATUS_TTL = 10.0
WS_SNAPSHOT_TTL = 60.0


@dataclass
class ReceiverState:
    reachable: bool = False
    current_profile: str | None = None
    message: str | None = None
    checked_at: float = float("-inf")  # monotonic() can be < TTL right after boot


@dataclass
class WsSnapshot:
    profiles: list[dict] = field(default_factory=list)
    bookmarks: list[dict] = field(default_factory=list)
    current_profile: str | None = None
    taken_at: float = float("-inf")


def profiles_from_status(status: dict, ws_profiles: list[dict]) -> list[Profile]:
    """status.json has coverage but no ids; the websocket `profiles` list has ids named
    "<SDR name> <profile name>". Match by that name, falling back to position."""
    by_name = {str(p.get("name")): str(p.get("id")) for p in ws_profiles if p.get("id")}
    ordered_ids = [str(p.get("id")) for p in ws_profiles if p.get("id")]
    result: list[Profile] = []
    position = 0
    for sdr in status.get("sdrs") or []:
        sdr_name = str(sdr.get("name") or "")
        for prof in sdr.get("profiles") or []:
            name = f"{sdr_name} {prof.get('name', '')}".strip()
            pid = by_name.get(name)
            if pid is None and position < len(ordered_ids):
                pid = ordered_ids[position]
            position += 1
            try:
                center = int(prof["center_freq"])
                rate = int(prof.get("sample_rate", prof.get("samp_rate")))
            except (KeyError, TypeError, ValueError):
                continue
            if pid:
                result.append(Profile(pid, name, center, rate))
    return result


class ReceiverProbe:
    def __init__(self, http: aiohttp.ClientSession, config: Config) -> None:
        self._http = http
        self._config = config
        self.state = ReceiverState()
        self._status: dict = {}
        self._snapshot = WsSnapshot()
        self._lock = asyncio.Lock()
        self._ws_lock = asyncio.Lock()
        self.fallback_profiles: list[Profile] = []

    async def refresh(self, force: bool = False) -> ReceiverState:
        async with self._lock:
            now = time.monotonic()
            if not force and now - self.state.checked_at < STATUS_TTL:
                return self.state
            try:
                timeout = aiohttp.ClientTimeout(total=5)
                async with self._http.get(self._config.status_url, timeout=timeout) as resp:
                    resp.raise_for_status()
                    self._status = await resp.json(content_type=None)
                self.state.reachable = True
                self.state.message = None
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as exc:
                log.info("receiver status check failed: %s", exc)
                self.state.reachable = False
                self.state.message = "Receiver offline or unreachable"
            self.state.checked_at = now
            return self.state

    def note_live(self, current_profile: str | None) -> None:
        """A live session saw the receiver; trust it over the cached probe."""
        self.state.reachable = True
        self.state.message = None
        if current_profile:
            self.state.current_profile = current_profile

    async def ws_snapshot(self) -> WsSnapshot:
        """Fallback only: briefly connect to learn profile ids, current band and its bookmarks.
        Cached for a minute to stay clear of OpenWebRX+'s bot scoring (research R5)."""
        async with self._ws_lock:
            if time.monotonic() - self._snapshot.taken_at < WS_SNAPSHOT_TTL:
                return self._snapshot
            conn = OwrxConnection(self._http, self._config)
            try:
                await conn.connect()
                # profiles and bookmarks follow the first config; don't race them
                if not await conn.wait_for_lists(min(3.0, self._config.connect_timeout)):
                    log.info("fallback snapshot: receiver did not send both its profiles and bookmarks")
                self._snapshot = WsSnapshot(conn.profiles, conn.bookmarks, conn.profile_id, time.monotonic())
                self.note_live(conn.profile_id)
            except ReceiverError as exc:
                log.info("fallback snapshot failed: %s", exc)
                self._snapshot.taken_at = time.monotonic()
            finally:
                await conn.close()
            return self._snapshot

    async def fallback_catalog(self) -> tuple[list[Bookmark], list[Profile]]:
        snap = await self.ws_snapshot()
        profiles = profiles_from_status(self._status, snap.profiles)
        self.fallback_profiles = profiles
        if snap.current_profile and not self.state.current_profile:
            self.state.current_profile = snap.current_profile
        return merge_bookmarks([snap.bookmarks]), profiles
