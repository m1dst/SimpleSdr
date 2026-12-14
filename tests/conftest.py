"""Shared fixtures: test ADPCM encoder, fake OpenWebRX receiver, sample OpenWebRX data dirs."""
from __future__ import annotations

import asyncio
import json
import math
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp import web

from simplesdr.adpcm import INDEX_TABLE, STEP_TABLE

# ---------------------------------------------------------------------------
# ADPCM encoder (port of csdr AdpcmCodec/AdpcmEncoder(sync=true))
# ---------------------------------------------------------------------------


class _Codec:
    def __init__(self) -> None:
        self.index = 0
        self.prev = 0

    def decode(self, code: int) -> int:
        step = STEP_TABLE[self.index]
        diff = step >> 3
        if code & 1:
            diff += step >> 2
        if code & 2:
            diff += step >> 1
        if code & 4:
            diff += step
        if code & 8:
            diff = -diff
        self.prev = max(-32768, min(32767, self.prev + diff))
        self.index = max(0, min(88, self.index + INDEX_TABLE[code]))
        return self.prev

    def encode(self, sample: int) -> int:
        diff = sample - self.prev
        step = STEP_TABLE[self.index]
        code = 0
        if diff < 0:
            code = 8
            diff = -diff
        if diff >= step:
            code |= 4
            diff -= step
        step >>= 1
        if diff >= step:
            code |= 2
            diff -= step
        step >>= 1
        if diff >= step:
            code |= 1
        self.decode(code)
        return code


class SyncAdpcmEncoder:
    """Stateful: successive encode() calls continue the same stream, like csdr."""

    def __init__(self, stereo: bool = False) -> None:
        self.stereo = stereo
        self.left = _Codec()
        self.right = _Codec()
        self.counter = 0
        self.recon: list[int] = []  # what an exact decoder must output (left/mono)

    def encode(self, samples: list[int], right: list[int] | None = None) -> bytes:
        out = bytearray()
        units = len(samples) // 2
        for i in range(units):
            if self.counter <= 0:
                out += b"SYNC"
                out += struct.pack("<hh", self.left.index, self.left.prev)
                if self.stereo:
                    out += struct.pack("<hh", self.right.index, self.right.prev)
                self.counter = 1001
            self.counter -= 1
            lo = self.left.encode(samples[2 * i])
            self.recon.append(self.left.prev)
            hi = self.left.encode(samples[2 * i + 1])
            self.recon.append(self.left.prev)
            out.append(lo | hi << 4)
            if self.stereo:
                assert right is not None
                out.append(self.right.encode(right[2 * i]) | self.right.encode(right[2 * i + 1]) << 4)
        return bytes(out)


def tone(n: int, rate: int, freq: float = 440.0, amp: int = 8000, start: int = 0) -> list[int]:
    return [int(amp * math.sin(2 * math.pi * freq * (start + i) / rate)) for i in range(n)]


@pytest.fixture
def adpcm_encoder():
    return SyncAdpcmEncoder


# ---------------------------------------------------------------------------
# Sample OpenWebRX data
# ---------------------------------------------------------------------------

SETTINGS = {
    "receiver_name": "Test",
    "aprs_password": "secret-not-for-browser",
    "sdrs": {
        "rtl": {
            "name": "RTL",
            "type": "rtl_sdr",
            "profiles": {
                "fm": {"name": "FM Broadcast", "center_freq": 98000000, "samp_rate": 2400000, "start_mod": "wfm"},
                "air": {"name": "Airband", "center_freq": 125000000, "samp_rate": 2400000, "start_mod": "am"},
            },
        },
        "off": {
            "name": "Disabled",
            "enabled": False,
            "profiles": {"x": {"name": "X", "center_freq": 10000000, "samp_rate": 2400000}},
        },
    },
}

BOOKMARKS = [
    {"name": "Local FM", "frequency": 98400000, "modulation": "wfm"},
    {"name": "Classic FM", "frequency": 97100000, "modulation": "wfm"},
    {"name": "Tower", "frequency": 124500000, "modulation": "am"},
    {"name": "Packet", "frequency": 124800000, "modulation": "packet"},
    {"name": "Shortwave", "frequency": 10000000, "modulation": "am"},
    {"name": "", "frequency": 1, "modulation": "am"},
]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    (d / "settings.json").write_text(json.dumps(SETTINGS))
    (d / "bookmarks.json").write_text(json.dumps(BOOKMARKS))
    return d


@pytest.fixture
def etc_dir(tmp_path: Path) -> Path:
    d = tmp_path / "etc"
    (d / "bookmarks.d" / "r1").mkdir(parents=True)
    (d / "bookmarks.d" / "common.json").write_text(json.dumps([
        {"name": "Plus Extra", "frequency": 98800000, "modulation": "wfm"},
    ]))
    (d / "bookmarks.d" / "r1" / "region.json").write_text(json.dumps([
        {"name": "Region Air", "frequency": 125500000, "modulation": "am"},
    ]))
    return d


# ---------------------------------------------------------------------------
# Fake OpenWebRX
# ---------------------------------------------------------------------------

PROFILES = {
    "rtl|fm": {"center_freq": 98000000, "samp_rate": 2400000, "name": "RTL FM Broadcast"},
    "rtl|air": {"center_freq": 125000000, "samp_rate": 2400000, "name": "RTL Airband"},
}


@dataclass
class FakeReceiver:
    profile: str = "rtl|fm"
    compression: str = "adpcm"
    full: bool = False
    locked: set = field(default_factory=set)
    silent: bool = False  # never send audio
    received: list = field(default_factory=list)
    clients: set = field(default_factory=set)
    connects: int = 0
    url: str = ""

    def config_msg(self) -> str:
        sdr, prof = self.profile.split("|")
        p = PROFILES[self.profile]
        return json.dumps({"type": "config", "value": {
            "sdr_id": sdr, "profile_id": prof, "center_freq": p["center_freq"], "samp_rate": p["samp_rate"],
            "audio_compression": self.compression, "start_mod": "wfm",
        }})

    async def broadcast_profile(self, profile: str) -> None:
        self.profile = profile
        for ws in list(self.clients):
            if not ws.closed:
                await ws.send_str(self.config_msg())

    async def drop_all(self) -> None:
        for ws in list(self.clients):
            await ws.close()

    def messages(self, kind: str) -> list[dict]:
        return [m for m in self.received if m.get("type") == kind]

    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connects += 1
        msg = await ws.receive()
        assert msg.data.startswith("SERVER DE CLIENT")
        await ws.send_str("CLIENT DE SERVER server=openwebrx version=v1.2.2")
        if self.full:
            await ws.send_str(json.dumps({"type": "backoff", "reason": "Too many clients"}))
            await ws.close()
            return ws
        self.clients.add(ws)
        await ws.send_str(self.config_msg())
        await ws.send_str(json.dumps({"type": "profiles", "value": [
            {"id": k, "name": v["name"]} for k, v in PROFILES.items()
        ]}))
        await ws.send_str(json.dumps({"type": "bookmarks", "value": [
            {"name": "Live FM", "frequency": 98400000, "modulation": "wfm"},
        ]}))
        audio_task: asyncio.Task | None = None
        try:
            async for msg in ws:
                data = json.loads(msg.data)
                self.received.append(data)
                if data.get("type") == "selectprofile":
                    target = data["params"]["profile"]
                    if target in self.locked and data["params"].get("key") != "memagic":
                        continue
                    await self.broadcast_profile(target)
                elif data.get("type") == "dspcontrol" and data.get("action") == "start":
                    params = {}
                    for m in self.messages("dspcontrol"):
                        params.update(m.get("params") or {})
                    if audio_task:
                        audio_task.cancel()
                    if not self.silent:
                        audio_task = asyncio.create_task(self._send_audio(ws, params.get("mod", "am")))
        finally:
            if audio_task:
                audio_task.cancel()
            self.clients.discard(ws)
        return ws

    async def _send_audio(self, ws: web.WebSocketResponse, mod: str) -> None:
        hd = mod == "wfm"
        rate, channel = (48000, 0x04) if hd else (12000, 0x02)
        enc = SyncAdpcmEncoder()
        block = rate // 20  # 50 ms
        pos = 0
        fft = bytes([0x01]) + bytes(512)
        try:
            while not ws.closed:
                samples = tone(block, rate, start=pos)
                pos += block
                if self.compression == "adpcm":
                    payload = enc.encode(samples)
                else:
                    payload = struct.pack(f"<{len(samples)}h", *samples)
                # split into two frames at an odd boundary to exercise reassembly
                cut = len(payload) // 3 + 1
                await ws.send_bytes(bytes([channel]) + payload[:cut])
                await ws.send_bytes(bytes([channel]) + payload[cut:])
                await ws.send_bytes(fft)
                await asyncio.sleep(0.05)
        except (ConnectionResetError, asyncio.CancelledError):
            pass

    async def status_handler(self, request: web.Request) -> web.Response:
        return web.json_response({
            "receiver": {"name": "Fake"},
            "max_clients": 20,
            "sdrs": [{"name": "RTL", "profiles": [
                {"name": "FM Broadcast", "center_freq": 98000000, "sample_rate": 2400000},
                {"name": "Airband", "center_freq": 125000000, "sample_rate": 2400000},
            ]}],
        })


@pytest.fixture
async def fake_receiver(aiohttp_server):
    rx = FakeReceiver()
    app = web.Application()
    app.router.add_get("/ws/", rx.ws_handler)
    app.router.add_get("/status.json", rx.status_handler)
    server = await aiohttp_server(app)
    rx.url = str(server.make_url("")).rstrip("/")
    yield rx
    await rx.drop_all()


@pytest.fixture
def encoder_path() -> str:
    """lame or ffmpeg, whichever is installed (SIMPLESDR_TEST_ENCODER forces one)."""
    import os
    forced = os.environ.get("SIMPLESDR_TEST_ENCODER")
    path = shutil.which(forced) if forced else (shutil.which("lame") or shutil.which("ffmpeg"))
    if not path:
        pytest.skip("neither lame nor ffmpeg installed")
    return path
