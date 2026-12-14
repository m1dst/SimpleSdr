"""Demo mode: SimpleSdr with a built-in fake OpenWebRX receiver.

    python -m simplesdr.demo            # then open http://<this computer>:8080 on your phone
    docker run --rm -p 8080:8080 ghcr.io/m1dst/simplesdr python -m simplesdr.demo

The fake receiver speaks the same websocket protocol as OpenWebRX (handshake, config, profiles,
bookmarks, selectprofile, dspcontrol, IMA ADPCM "SYNC" audio). Every station plays a gently pulsing
test tone whose pitch depends on the station, so switching bookmarks or bands is audible.
The automated tests use the same fake receiver.
"""
from __future__ import annotations

import asyncio
import html
import json
import math
import os
import socket
import struct
import sys
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web

from .adpcm import INDEX_TABLE, STEP_TABLE
from .catalog import Profile, parse_profiles

# ---------------------------------------------------------------------------
# ADPCM encoder (port of csdr AdpcmCodec / AdpcmEncoder(sync=true))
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
        for i in range(len(samples) // 2):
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


def station_tone(n: int, rate: int, pitch: float, start: int) -> list[int]:
    """Test tone with a slow 'breathing' level so it is obviously live audio."""
    out = []
    for i in range(start, start + n):
        t = i / rate
        level = 0.55 + 0.45 * math.sin(2 * math.pi * 0.5 * t)
        out.append(int(7000 * level * math.sin(2 * math.pi * pitch * t)))
    return out


NOTES = (262, 294, 330, 392, 440, 523, 587, 659, 784, 880)  # C major pentatonic, two octaves


def pitch_for(frequency: int) -> float:
    """Distinct, pleasant pitch per station frequency (stable across runs)."""
    return float(NOTES[zlib.crc32(str(int(frequency)).encode()) % len(NOTES)])


# ---------------------------------------------------------------------------
# Fake OpenWebRX receiver
# ---------------------------------------------------------------------------


@dataclass
class FakeReceiver:
    settings: dict
    bookmarks: list = field(default_factory=list)
    profile: str = ""
    compression: str = "adpcm"
    full: bool = False  # answer every client with "backoff"
    locked: set = field(default_factory=set)  # profile ids needing the magic key "memagic"
    silent: bool = False  # never send audio
    received: list = field(default_factory=list)
    clients: set = field(default_factory=set)
    connects: int = 0
    url: str = ""
    # admin login + bookmark editor (/login, /settings/bookmarks), as in OpenWebRX 1.x / Plus
    admin_user: str = "admin"
    admin_password: str = "secret"
    admin_style: str = "upstream"  # or "plus" (extra columns)
    remote_config: bool = True  # False: Plus refusing logins from a non-local address (403)
    sessions: set = field(default_factory=set)
    logins: int = 0
    plus_order: bool = False  # OpenWebRX+ sends bookmarks before profiles

    def __post_init__(self) -> None:
        self.profiles: dict[str, Profile] = {p.id: p for p in parse_profiles(self.settings)}
        if not self.profile:
            self.profile = next(iter(self.profiles))

    # -- messages -------------------------------------------------------------
    def config_msg(self) -> str:
        sdr, prof = self.profile.split("|")
        p = self.profiles[self.profile]
        return json.dumps({"type": "config", "value": {
            "sdr_id": sdr, "profile_id": prof, "center_freq": p.center_freq, "samp_rate": p.samp_rate,
            "audio_compression": self.compression, "start_mod": "wfm",
        }})

    def bookmarks_msg(self) -> str:
        """Like OpenWebRX: only bookmarks inside the current band."""
        p = self.profiles[self.profile]
        low, high = p.center_freq - p.samp_rate / 2, p.center_freq + p.samp_rate / 2
        inside = [b for b in self.bookmarks if low <= int(b.get("frequency", 0)) <= high]
        return json.dumps({"type": "bookmarks", "value": inside})

    def pitch(self, frequency: int) -> float:
        """Each known bookmark gets its own note; anything else a stable hashed one."""
        for i, b in enumerate(self.bookmarks):
            if abs(int(b.get("frequency", 0)) - frequency) < 500:
                return float(NOTES[i % len(NOTES)])
        return pitch_for(frequency)

    def messages(self, kind: str) -> list[dict]:
        return [m for m in self.received if m.get("type") == kind]

    async def broadcast_profile(self, profile: str) -> None:
        """Switch band for everyone, as the real SDR does."""
        self.profile = profile
        for ws in list(self.clients):
            if not ws.closed:
                await ws.send_str(self.config_msg())
                await ws.send_str(self.bookmarks_msg())

    async def drop_all(self) -> None:
        for ws in list(self.clients):
            await ws.close()

    # -- HTTP -----------------------------------------------------------------
    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connects += 1
        msg = await ws.receive()
        if msg.type != web.WSMsgType.TEXT or not msg.data.startswith("SERVER DE CLIENT"):
            await ws.close()
            return ws
        await ws.send_str("CLIENT DE SERVER server=openwebrx version=v1.2.2-demo")
        if self.full:
            await ws.send_str(json.dumps({"type": "backoff", "reason": "Too many clients"}))
            await ws.close()
            return ws
        self.clients.add(ws)
        await ws.send_str(self.config_msg())
        profiles_msg = json.dumps({"type": "profiles", "value": [
            {"id": p.id, "name": p.name} for p in self.profiles.values()
        ]})
        if self.plus_order:
            await ws.send_str(self.bookmarks_msg())
            await asyncio.sleep(0.05)  # Plus sends bands/features/modes in between
            await ws.send_str(profiles_msg)
        else:
            await ws.send_str(profiles_msg)
            await ws.send_str(self.bookmarks_msg())
        audio_task: asyncio.Task | None = None
        params: dict = {}
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                self.received.append(data)
                if data.get("type") == "selectprofile":
                    target = data["params"]["profile"]
                    if target not in self.profiles:
                        continue
                    if target in self.locked and data["params"].get("key") != "memagic":
                        continue
                    await self.broadcast_profile(target)
                elif data.get("type") == "dspcontrol":
                    params.update(data.get("params") or {})
                    if data.get("action") == "start":
                        if audio_task:
                            audio_task.cancel()
                        if not self.silent:
                            audio_task = asyncio.create_task(
                                self._send_audio(ws, params.get("mod", "am"),
                                                 self.profiles[self.profile].center_freq
                                                 + int(params.get("offset_freq", 0)))
                            )
        finally:
            if audio_task:
                audio_task.cancel()
            self.clients.discard(ws)
        return ws

    async def _send_audio(self, ws: web.WebSocketResponse, mod: str, frequency: int) -> None:
        rate, channel = (48000, 0x04) if mod == "wfm" else (12000, 0x02)
        enc = SyncAdpcmEncoder()
        block = rate // 20  # 50 ms
        pitch = self.pitch(frequency)
        pos = 0
        fft = bytes([0x01]) + bytes(512)
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        try:
            while not ws.closed:
                samples = station_tone(block, rate, pitch, pos)
                pos += block
                if self.compression == "adpcm":
                    payload = enc.encode(samples)
                else:
                    payload = struct.pack(f"<{len(samples)}h", *samples)
                # split into two frames, like real websocket chunking: ADPCM at an odd
                # byte boundary; raw PCM only on whole samples, as OpenWebRX sends it
                cut = len(payload) // 3 + 1
                if self.compression != "adpcm":
                    cut -= cut % 2
                await ws.send_bytes(bytes([channel]) + payload[:cut])
                await ws.send_bytes(bytes([channel]) + payload[cut:])
                await ws.send_bytes(fft)
                next_at += 0.05  # real-time pacing without drift
                await asyncio.sleep(max(0.0, next_at - loop.time()))
        except (ConnectionResetError, asyncio.CancelledError):
            pass

    async def status_handler(self, request: web.Request) -> web.Response:
        sdrs = []
        for sdr_id, sdr in (self.settings.get("sdrs") or {}).items():
            if sdr.get("enabled", True) is False:
                continue
            sdrs.append({"name": sdr.get("name", sdr_id), "profiles": [
                {"name": p.get("name", pid), "center_freq": p["center_freq"], "sample_rate": p["samp_rate"]}
                for pid, p in (sdr.get("profiles") or {}).items()
            ]})
        return web.json_response({"receiver": {"name": "SimpleSdr demo"}, "max_clients": 20, "sdrs": sdrs})

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/ws/", self.ws_handler)
        app.router.add_get("/status.json", self.status_handler)
        app.router.add_post("/login", self.login_handler)
        app.router.add_get("/settings/bookmarks", self.bookmark_editor_handler)
        return app

    async def login_handler(self, request: web.Request) -> web.Response:
        if not self.remote_config:
            return web.Response(status=403, text="access forbidden")
        if "ref" not in request.query:
            return web.Response(status=500, text="KeyError: 'ref'")  # like OpenWebRX 1.x
        form = await request.post()
        if form.get("user") == self.admin_user and form.get("password") == self.admin_password:
            self.logins += 1
            key = f"session-{self.logins}"
            self.sessions.add(key)
            resp = web.Response(status=303, headers={"Location": request.query["ref"]})
            resp.set_cookie("owrx-session", key)
            return resp
        return web.Response(status=303, headers={"Location": "login?ref=" + request.query["ref"]})

    async def bookmark_editor_handler(self, request: web.Request) -> web.Response:
        if request.cookies.get("owrx-session") not in self.sessions:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return web.Response(status=403, text="{}")
            return web.Response(status=303, headers={"Location": "login?ref=settings/bookmarks"})
        rows = []
        for i, b in enumerate(self.bookmarks):
            esc = html.escape
            extra = ""
            if self.admin_style == "plus":
                extra = ('<td data-editor="underlying" data-value="">None</td>'
                         f'<td data-editor="description" data-value="{esc(b.get("description", ""))}"></td>'
                         '<td data-editor="scannable" data-value="true">&check;</td>')
            rows.append(
                f'<tr data-id="{1000 + i}">'
                f'<td data-editor="name" data-value="{esc(b["name"])}">{esc(b["name"])}</td>'
                f'<td data-editor="frequency" data-value="{b["frequency"]}" class="frequency">{b["frequency"] / 1e6:g} MHz</td>'
                f'<td data-editor="modulation" data-value="{esc(b["modulation"])}">{esc(b["modulation"].upper())}</td>'
                f'{extra}<td><button type="button" class="btn btn-sm btn-danger bookmark-delete">delete</button></td>'
                "</tr>"
            )
        table = ('<table class="table" data-modes=\'{"am": "AM"}\'><tr><th>Name</th><th>Frequency</th>'
                 "<th>Modulation</th><th>Actions</th></tr>" + "".join(rows) + "</table>")
        return web.Response(text=f"<html><body><h1>Bookmarks</h1>{table}</body></html>", content_type="text/html")


# ---------------------------------------------------------------------------
# Demo data and entry point
# ---------------------------------------------------------------------------

DEMO_SETTINGS = {
    "sdrs": {
        "demo": {
            "name": "Demo SDR",
            "profiles": {
                "fm": {"name": "FM Broadcast", "center_freq": 98_000_000, "samp_rate": 2_400_000},
                "air": {"name": "Airband", "center_freq": 125_000_000, "samp_rate": 2_400_000},
                "2m": {"name": "2m Amateur", "center_freq": 145_000_000, "samp_rate": 2_400_000},
            },
        }
    }
}

DEMO_BOOKMARKS = [
    {"name": "Demo FM One", "frequency": 97_100_000, "modulation": "wfm"},
    {"name": "Demo FM Two", "frequency": 98_400_000, "modulation": "wfm"},
    {"name": "Demo FM Three", "frequency": 99_000_000, "modulation": "wfm"},
    {"name": "Tower", "frequency": 124_500_000, "modulation": "am"},
    {"name": "Approach", "frequency": 125_650_000, "modulation": "am"},
    {"name": "ACARS", "frequency": 125_800_000, "modulation": "acars"},
    {"name": "2m Calling", "frequency": 145_500_000, "modulation": "nfm"},
    {"name": "Local Repeater", "frequency": 145_700_000, "modulation": "nfm"},
    {"name": "SSB Calling", "frequency": 144_300_000, "modulation": "usb"},
    {"name": "Shortwave Broadcast", "frequency": 9_410_000, "modulation": "am"},
]


def _lan_addresses() -> list[str]:
    addrs: set[str] = set()
    try:  # the address used for outgoing traffic (UDP connect sends nothing)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            addrs.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    # skip loopback and link-local (169.254.x: no network, a phone can never reach it)
    return sorted(a for a in addrs if not a.startswith(("127.", "169.254.")))


async def _run(port: int) -> None:
    import logging

    from .app import create_app
    from .config import Config
    from .encoder import find_encoder

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    encoder = find_encoder(os.environ.get("ENCODER_PATH", ""))
    if not Path(encoder).exists() and not __import__("shutil").which(encoder):
        print("simplesdr demo: needs 'lame' or 'ffmpeg' on PATH to encode audio", file=sys.stderr)
        sys.exit(2)

    data_dir = Path(tempfile.mkdtemp(prefix="simplesdr-demo-"))
    (data_dir / "settings.json").write_text(json.dumps(DEMO_SETTINGS), encoding="utf-8")
    (data_dir / "bookmarks.json").write_text(json.dumps(DEMO_BOOKMARKS), encoding="utf-8")

    rx = FakeReceiver(DEMO_SETTINGS, DEMO_BOOKMARKS, compression="none")
    rx_runner = web.AppRunner(rx.make_app())
    await rx_runner.setup()
    rx_site = web.TCPSite(rx_runner, "127.0.0.1", 0)
    await rx_site.start()
    rx_port = rx_site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    config = Config(
        owrx_url=f"http://127.0.0.1:{rx_port}",
        owrx_data_dir=data_dir,
        owrx_etc_dir=data_dir / "none",
        port=port,
        encoder_path=encoder,
        profile_switch_interval=1.0,
    )
    runner = web.AppRunner(create_app(config))
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()

    print("\nSimpleSdr demo is running with a fake receiver (test tones, no radio needed).")
    if os.path.exists("/.dockerenv"):
        # inside a container our addresses are Docker-internal; the published port is on the host
        print(f"  Open http://<this computer's IP>:{port}/ on your phone (same Wi-Fi),")
        print(f"  or http://localhost:{port}/ here (if you published another port with -p, use that).")
    else:
        print(f"  On this computer:  http://localhost:{port}/")
        for addr in _lan_addresses():
            print(f"  On your phone:     http://{addr}:{port}/   (same Wi-Fi)")
    print("Press Ctrl+C to stop.\n")
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await rx_runner.cleanup()


def main() -> int:
    port = int(os.environ.get("PORT", "8080"))
    try:
        asyncio.run(_run(port))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
