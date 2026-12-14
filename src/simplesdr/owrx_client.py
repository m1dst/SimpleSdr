"""Websocket client speaking OpenWebRX's browser-client protocol (research R3)."""
from __future__ import annotations

import asyncio
import json
import logging
from array import array
from typing import AsyncIterator, Callable

import aiohttp

from . import modes
from .adpcm import SyncAdpcmDecoder, pcm_from_raw
from .config import Config

log = logging.getLogger(__name__)

HANDSHAKE = "SERVER DE CLIENT client=openwebrx.js type=receiver"
OUTPUT_RATE = 12000
HD_OUTPUT_RATE = 48000

FRAME_FFT = 0x01
FRAME_AUDIO = 0x02
FRAME_SECONDARY_FFT = 0x03
FRAME_HD_AUDIO = 0x04
FRAME_HD_STEREO = 0x06

# channel -> (sample rate, stereo)
AUDIO_CHANNELS = {
    FRAME_AUDIO: (OUTPUT_RATE, False),
    FRAME_HD_AUDIO: (HD_OUTPUT_RATE, False),
    FRAME_HD_STEREO: (HD_OUTPUT_RATE, True),
}


class ReceiverError(Exception):
    """Base for problems talking to OpenWebRX; str() is shown to the user."""


class ReceiverUnavailable(ReceiverError):
    pass


class ReceiverBusy(ReceiverError):
    pass


class ReceiverLost(ReceiverError):
    pass


class ProfileSwitchFailed(ReceiverError):
    pass


class OwrxConnection:
    def __init__(self, http: aiohttp.ClientSession, config: Config) -> None:
        self._http = http
        self._config = config
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self.config: dict = {}
        self.profiles: list[dict] = []
        self.bookmarks: list[dict] = []
        # Set when each list has arrived. Order differs: OpenWebRX 1.x sends profiles before
        # bookmarks, OpenWebRX+ sends bookmarks first.
        self.profiles_seen = False
        self.bookmarks_seen = False
        self._config_changed = asyncio.Condition()
        self._audio: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._closed = asyncio.Event()
        self.close_reason: str | None = None
        self._expected_profile: str | None = None
        self._decoders: dict[int, SyncAdpcmDecoder] = {}
        self.on_profile_change: Callable[[str], None] | None = None

    # -- properties -----------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    @property
    def profile_id(self) -> str | None:
        sdr, prof = self.config.get("sdr_id"), self.config.get("profile_id")
        if sdr is None or prof is None:
            return None
        return f"{sdr}|{prof}"

    @property
    def center_freq(self) -> int | None:
        value = self.config.get("center_freq")
        return int(value) if value is not None else None

    @property
    def samp_rate(self) -> int | None:
        value = self.config.get("samp_rate")
        return int(value) if value is not None else None

    # -- lifecycle ------------------------------------------------------------
    async def connect(self) -> None:
        timeout = self._config.connect_timeout
        try:
            self._ws = await self._http.ws_connect(
                self._config.ws_url, timeout=aiohttp.ClientWSTimeout(ws_close=5), autoping=True,
                max_msg_size=0,
            )
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            raise ReceiverUnavailable(f"Receiver not reachable ({exc.__class__.__name__})") from exc

        await self._ws.send_str(HANDSHAKE)
        try:
            msg = await asyncio.wait_for(self._ws.receive(), timeout)
        except asyncio.TimeoutError as exc:
            await self._ws.close()
            raise ReceiverUnavailable("Receiver did not answer the handshake") from exc
        if msg.type != aiohttp.WSMsgType.TEXT or not msg.data.startswith("CLIENT DE SERVER"):
            await self._ws.close()
            raise ReceiverUnavailable("Unexpected handshake reply from receiver")

        await self._send({
            "type": "connectionproperties",
            "params": {"output_rate": OUTPUT_RATE, "hd_output_rate": HD_OUTPUT_RATE},
        })
        self._reader = asyncio.create_task(self._read_loop(), name="owrx-reader")
        try:
            await self._wait_for(lambda: self.profile_id is not None and self.center_freq is not None, timeout)
        except asyncio.TimeoutError as exc:
            reason = self.close_reason
            await self.close()
            if reason:
                raise ReceiverBusy(reason) from exc
            raise ReceiverUnavailable("Receiver sent no configuration") from exc
        if self.closed:
            raise ReceiverBusy(self.close_reason or "Receiver closed the connection")

    async def close(self) -> None:
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):
                pass
        self._mark_closed(self.close_reason or "closed")

    def _mark_closed(self, reason: str) -> None:
        if not self._closed.is_set():
            self.close_reason = reason
            self._closed.set()
            try:
                self._audio.put_nowait(None)
            except asyncio.QueueFull:
                self._drop_oldest_audio()
                self._audio.put_nowait(None)

    # -- commands -------------------------------------------------------------
    async def _send(self, obj: dict) -> None:
        if self._ws is None or self._ws.closed:
            raise ReceiverLost("Connection to receiver lost")
        await self._ws.send_str(json.dumps(obj))

    async def select_profile(self, profile_id: str, magic_key: str = "") -> None:
        if self.profile_id == profile_id:
            return
        params: dict = {"profile": profile_id}
        if magic_key:
            params["key"] = magic_key
        self._expected_profile = profile_id
        try:
            await self._send({"type": "selectprofile", "params": params})
            await self._wait_for(lambda: self.profile_id == profile_id, self._config.connect_timeout)
        except asyncio.TimeoutError as exc:
            raise ProfileSwitchFailed("Receiver did not switch band (profile may be locked)") from exc
        finally:
            self._expected_profile = None
        if self.closed:
            raise ReceiverLost(self.close_reason or "Connection to receiver lost")

    async def tune(self, modulation: str, frequency: int) -> None:
        center = self.center_freq
        if center is None:
            raise ReceiverLost("Receiver configuration unknown")
        self._decoders.clear()
        while not self._audio.empty():
            item = self._audio.get_nowait()
            if item is None:  # keep the close marker
                self._audio.put_nowait(None)
                break
        await self._send({"type": "dspcontrol", "params": modes.dsp_params(modulation, frequency - center)})
        await self._send({"type": "dspcontrol", "action": "start"})

    # -- incoming -------------------------------------------------------------
    async def _wait_for(self, predicate: Callable[[], bool], timeout: float) -> None:
        async def waiter() -> None:
            async with self._config_changed:
                await self._config_changed.wait_for(lambda: predicate() or self.closed)

        await asyncio.wait_for(waiter(), timeout)

    async def wait_for_lists(self, timeout: float) -> bool:
        """Wait until both the profiles list and the current band's bookmarks have arrived."""
        try:
            await self._wait_for(lambda: self.profiles_seen and self.bookmarks_seen, timeout)
        except asyncio.TimeoutError:
            return False
        return self.profiles_seen and self.bookmarks_seen

    async def _notify(self) -> None:
        async with self._config_changed:
            self._config_changed.notify_all()

    async def _read_loop(self) -> None:
        assert self._ws is not None
        reason = "Connection to receiver lost"
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    stop = await self._handle_text(msg.data)
                    if stop:
                        reason = stop
                        break
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    self._handle_binary(msg.data)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
        except asyncio.CancelledError:
            reason = "closed"
            raise
        except Exception:  # pragma: no cover - defensive
            log.exception("error reading from receiver")
        finally:
            self._mark_closed(reason)
            await self._notify()
            if self._ws is not None and not self._ws.closed:
                await self._ws.close()

    async def _handle_text(self, data: str) -> str | None:
        try:
            msg = json.loads(data)
        except ValueError:
            return None
        if not isinstance(msg, dict):
            return None
        kind, value = msg.get("type"), msg.get("value")
        if kind == "config" and isinstance(value, dict):
            before = self.profile_id
            self.config.update(value)
            after = self.profile_id
            if before is not None and after != before and after != self._expected_profile:
                log.info("receiver switched to %s by someone else", after)
                if self.on_profile_change is not None:
                    self.on_profile_change(after)
            await self._notify()
        elif kind == "profiles" and isinstance(value, list):
            self.profiles = value
            self.profiles_seen = True
            await self._notify()
        elif kind == "bookmarks" and isinstance(value, list):
            self.bookmarks = value
            self.bookmarks_seen = True
            await self._notify()
        elif kind == "backoff":
            reason = (value or {}).get("reason") if isinstance(value, dict) else None
            reason = reason or msg.get("reason") or "Too many clients"
            return f"Receiver refused connection: {reason}"
        elif kind in ("sdr_error", "demodulator_error"):
            log.warning("receiver reported %s: %s", kind, value)
        return None

    def _drop_oldest_audio(self) -> None:
        try:
            self._audio.get_nowait()
        except asyncio.QueueEmpty:
            pass

    def _handle_binary(self, data: bytes) -> None:
        if not data:
            return
        channel = data[0]
        if channel not in AUDIO_CHANNELS:
            return  # FFT and anything else
        if self._audio.full():
            self._drop_oldest_audio()
        self._audio.put_nowait((channel, bytes(data[1:])))

    async def audio(self) -> AsyncIterator[tuple[int, array]]:
        """Yield (sample_rate, mono int16 samples) until the connection closes."""
        compression = lambda: str(self.config.get("audio_compression", "adpcm")).lower()  # noqa: E731
        while True:
            item = await self._audio.get()
            if item is None:
                self._audio.put_nowait(None)
                raise ReceiverLost(self.close_reason or "Connection to receiver lost")
            channel, payload = item
            rate, stereo = AUDIO_CHANNELS[channel]
            if compression() == "adpcm":
                decoder = self._decoders.get(channel)
                if decoder is None:
                    decoder = self._decoders[channel] = SyncAdpcmDecoder(stereo=stereo)
                pcm = decoder.feed(payload)
            else:
                pcm = pcm_from_raw(payload, stereo=stereo)
            if len(pcm):
                yield rate, pcm
