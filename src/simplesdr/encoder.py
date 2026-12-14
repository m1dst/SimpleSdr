"""MP3 encoder subprocess: mono int16 PCM in, MP3 out (research R6).

Uses `lame` (tiny; what the Docker image ships) or falls back to `ffmpeg`.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
from array import array
from typing import AsyncIterator

log = logging.getLogger(__name__)

OUTPUT_RATE = 44100


class EncoderError(Exception):
    pass


def find_encoder(preferred: str = "") -> str:
    """Path of the encoder binary: explicit setting, else lame, else ffmpeg."""
    if preferred:
        return preferred
    for name in ("lame", "ffmpeg"):
        path = shutil.which(name)
        if path:
            return path
    return "lame"


class Mp3Encoder:
    def __init__(self, binary: str, input_rate: int, bitrate: str) -> None:
        self.binary = binary
        self.input_rate = input_rate
        self.bitrate = bitrate
        self._proc: asyncio.subprocess.Process | None = None

    @property
    def is_lame(self) -> bool:
        return "lame" in os.path.basename(self.binary).lower()

    def command(self) -> list[str]:
        if self.is_lame:
            kbps = self.bitrate.rstrip("kK")
            return [
                self.binary, "--quiet", "-r", "-s", f"{self.input_rate / 1000:g}", "--bitwidth", "16",
                "--signed", "--little-endian", "-m", "m", "-b", kbps, "--cbr",
                "--resample", f"{OUTPUT_RATE / 1000:g}", "--flush", "-", "-",
            ]
        return [
            self.binary, "-hide_banner", "-loglevel", "error", "-nostdin",
            # No probing/analysis buffering: start emitting MP3 immediately.
            "-probesize", "32", "-analyzeduration", "0", "-fflags", "+nobuffer",
            "-f", "s16le", "-ar", str(self.input_rate), "-ac", "1", "-i", "pipe:0",
            "-ar", str(OUTPUT_RATE), "-ac", "1",
            "-c:a", "libmp3lame", "-b:a", self.bitrate,
            "-flush_packets", "1", "-f", "mp3", "pipe:1",
        ]

    async def start(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.command(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except (OSError, ValueError) as exc:
            raise EncoderError(f"cannot start {self.binary}: {exc}") from exc

    async def write(self, pcm: array) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise EncoderError("encoder not running")
        data = pcm.tobytes()
        if array("h", [1]).tobytes() != b"\x01\x00":  # big-endian host
            swapped = array("h", pcm)
            swapped.byteswap()
            data = swapped.tobytes()
        try:
            proc.stdin.write(data)
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise EncoderError("encoder stopped") from exc

    async def chunks(self) -> AsyncIterator[bytes]:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise EncoderError("encoder not running")
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                return
            yield chunk

    async def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._proc = None
        if proc.stdin is not None and not proc.stdin.is_closing():
            with contextlib.suppress(Exception):
                proc.stdin.close()
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 2)
