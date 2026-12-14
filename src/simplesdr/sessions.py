"""Listening sessions (data-model.md "Listening session", research R5)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from typing import AsyncIterator, Callable

import aiohttp

from .catalog import Profile, ResolvedBookmark
from .config import Config
from .encoder import EncoderError, Mp3Encoder, find_encoder
from .owrx_client import OwrxConnection, ReceiverError, ReceiverLost

log = logging.getLogger(__name__)

SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
CONNECTING, PLAYING, STOPPED, ERROR = "connecting", "playing", "stopped", "error"
SESSION_IDLE_EXPIRY = 600.0


class Superseded(Exception):
    """A newer stream request for the same session took over."""


class Session:
    def __init__(self, session_id: str) -> None:
        self.id = session_id
        self.bookmark_id: str | None = None
        self.state = STOPPED
        self.message: str | None = None
        self.conn: OwrxConnection | None = None
        self.stream: "Stream | None" = None
        self.generation = 0
        self.setup_lock = asyncio.Lock()
        self.grace: asyncio.TimerHandle | None = None
        self.last_activity = time.monotonic()

    def to_json(self) -> dict:
        return {"state": self.state, "bookmark_id": self.bookmark_id, "message": self.message}


class Stream:
    """One HTTP audio response: receiver audio → MP3 encoder (lame/ffmpeg) → MP3 chunks."""

    def __init__(self, session: Session, resolved: ResolvedBookmark, generation: int) -> None:
        self.session = session
        self.resolved = resolved
        self.generation = generation
        self.encoder: Mp3Encoder | None = None
        self._audio_iter = None
        self._pump: asyncio.Task | None = None
        self.ended = asyncio.Event()
        self.ended_callback: Callable[[], None] | None = None

    @property
    def current(self) -> bool:
        return self.session.stream is self and self.session.generation == self.generation

    async def chunks(self) -> AsyncIterator[bytes]:
        assert self.encoder is not None
        async for chunk in self.encoder.chunks():
            yield chunk

    def fail(self, message: str) -> None:
        if self.current:
            self.session.state = ERROR
            self.session.message = message
        log.info("session %s stream ended: %s", self.session.id, message)
        self.stop()

    def stop(self) -> None:
        if self._pump is not None and not self._pump.done():
            self._pump.cancel()
        elif self._pump is None:
            asyncio.ensure_future(self._close_encoder())

    async def _close_encoder(self) -> None:
        if self.encoder is not None:
            await self.encoder.close()
        if self._audio_iter is not None:
            with contextlib.suppress(Exception):
                await self._audio_iter.aclose()
        self.ended.set()
        if self.ended_callback is not None:
            self.ended_callback()

    async def _run_pump(self, timeout: float) -> None:
        assert self.encoder is not None and self._audio_iter is not None
        try:
            while True:
                rate, pcm = await asyncio.wait_for(anext(self._audio_iter), timeout)
                if rate != self.encoder.input_rate:
                    continue  # different channel (should not happen within one stream)
                await self.encoder.write(pcm)
                self.session.last_activity = time.monotonic()
        except asyncio.TimeoutError:
            self.fail("No audio from receiver")
        except ReceiverError as exc:
            self.fail(str(exc))
        except EncoderError as exc:
            self.fail(f"Audio encoder failed: {exc}")
        except StopAsyncIteration:
            self.fail("Connection to receiver lost")
        except asyncio.CancelledError:
            pass
        finally:
            await self._close_encoder()


class SessionManager:
    def __init__(
        self,
        http: aiohttp.ClientSession,
        config: Config,
        profiles: Callable[[], list[Profile]],
        on_live: Callable[[str | None], None] | None = None,
        encoder_factory: Callable[[int], Mp3Encoder] | None = None,
    ) -> None:
        self._http = http
        self._config = config
        self._profiles = profiles
        self._on_live = on_live or (lambda _p: None)
        binary = find_encoder(config.encoder_path)
        self._encoder_factory = encoder_factory or (
            lambda rate: Mp3Encoder(binary, rate, config.audio_bitrate)
        )
        self.sessions: dict[str, Session] = {}
        self._live_streams: set[Stream] = set()  # until their encoder has fully exited
        self._switch_lock = asyncio.Lock()
        self._last_switch = float("-inf")  # monotonic() starts near 0 at boot
        self._cleanup_task: asyncio.Task | None = None

    # -- public API -----------------------------------------------------------
    @staticmethod
    def valid_id(session_id: str) -> bool:
        return bool(SESSION_ID.match(session_id or ""))

    def get(self, session_id: str) -> Session | None:
        return self.sessions.get(session_id)

    def current_profile(self) -> str | None:
        for s in self.sessions.values():
            if s.conn is not None and not s.conn.closed and s.conn.profile_id:
                return s.conn.profile_id
        return None

    def live_connections(self) -> int:
        return sum(1 for s in self.sessions.values() if s.conn is not None and not s.conn.closed)

    async def start(self, session_id: str, resolved: ResolvedBookmark) -> Stream:
        """Connect/switch/tune and wait for first audio. Raises ReceiverError, Superseded."""
        sess = self.sessions.get(session_id)
        if sess is None:
            sess = self.sessions[session_id] = Session(session_id)
        sess.generation += 1
        generation = sess.generation
        self._end_stream(sess)  # FR-004: one stream per session
        self._cancel_grace(sess)
        sess.state, sess.message = CONNECTING, None
        sess.bookmark_id = resolved.bookmark.id
        sess.last_activity = time.monotonic()

        def check() -> None:
            if sess.generation != generation:
                raise Superseded()

        async with sess.setup_lock:
            check()
            stream = Stream(sess, resolved, generation)
            try:
                conn = await self._connection(sess)
                check()
                assert resolved.profile is not None
                if conn.profile_id != resolved.profile.id:
                    await self._switch(conn, resolved.profile.id)
                    check()
                self._on_live(conn.profile_id)
                bm = resolved.bookmark
                await conn.tune(bm.modulation, bm.frequency)
                stream._audio_iter = conn.audio()
                rate, first = await asyncio.wait_for(anext(stream._audio_iter), self._config.no_audio_timeout)
                check()
                stream.encoder = self._encoder_factory(rate)
                await stream.encoder.start()
                await stream.encoder.write(first)
            except asyncio.TimeoutError:
                await stream._close_encoder()
                self._fail_setup(sess, generation, "No audio from receiver")
                raise ReceiverLost("No audio from receiver") from None
            except ReceiverError as exc:
                await stream._close_encoder()
                self._fail_setup(sess, generation, str(exc))
                raise
            except EncoderError as exc:
                await stream._close_encoder()
                self._fail_setup(sess, generation, f"Audio encoder failed: {exc}")
                raise ReceiverError(f"Audio encoder failed: {exc}") from exc
            except (Superseded, asyncio.CancelledError, StopAsyncIteration) as exc:
                await stream._close_encoder()
                if sess.generation == generation:
                    sess.state = STOPPED
                    self._schedule_grace(sess)
                if isinstance(exc, StopAsyncIteration):
                    raise ReceiverLost("Connection to receiver lost") from None
                raise
            sess.stream = stream
            sess.state = PLAYING
            self._live_streams.add(stream)
            stream.ended_callback = lambda st=stream: self._live_streams.discard(st)
            stream._pump = asyncio.create_task(self._pump_wrapper(stream), name=f"pump-{sess.id}")
            log.info("session %s playing %s (%d Hz %s)", sess.id, bm.name, bm.frequency, bm.modulation)
            return stream

    async def finish(self, stream: Stream) -> None:
        """Called by the HTTP handler when its response ends (client gone or stream over).

        Bookkeeping happens synchronously first: aiohttp may cancel the handler task right after
        a client disconnects, and that must not leave the session stuck in "playing".
        """
        sess = stream.session
        stream.stop()
        if stream.current:
            sess.stream = None
            if sess.state != ERROR:
                sess.state, sess.message = STOPPED, None
            self._schedule_grace(sess)
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.shield(asyncio.wait_for(stream.ended.wait(), 3))

    def stop(self, session_id: str) -> None:
        sess = self.sessions.get(session_id)
        if sess is None:
            return
        sess.generation += 1
        self._end_stream(sess)
        sess.state, sess.message = STOPPED, None
        self._schedule_grace(sess)

    async def close(self) -> None:
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
        streams = list(self._live_streams)
        for sess in list(self.sessions.values()):
            self._end_stream(sess)
            self._cancel_grace(sess)
            if sess.conn is not None:
                await sess.conn.close()
        for stream in streams:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stream.ended.wait(), 3)
        self.sessions.clear()

    def start_cleanup(self) -> None:
        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="session-cleanup")

    # -- internals ------------------------------------------------------------
    async def _pump_wrapper(self, stream: Stream) -> None:
        await stream._run_pump(self._config.no_audio_timeout)

    def _fail_setup(self, sess: Session, generation: int, message: str) -> None:
        if sess.generation == generation:
            sess.state, sess.message = ERROR, message
            self._schedule_grace(sess)
        log.info("session %s failed to start: %s", sess.id, message)

    def _end_stream(self, sess: Session) -> None:
        if sess.stream is not None:
            sess.stream.stop()
            sess.stream = None

    async def _connection(self, sess: Session) -> OwrxConnection:
        if sess.conn is not None and not sess.conn.closed:
            return sess.conn
        conn = OwrxConnection(self._http, self._config)
        await conn.connect()
        conn.on_profile_change = lambda new_id, s=sess, c=conn: asyncio.ensure_future(
            self._external_change(s, c, new_id)
        )
        sess.conn = conn
        self._on_live(conn.profile_id)
        return conn

    async def _switch(self, conn: OwrxConnection, profile_id: str) -> None:
        async with self._switch_lock:
            wait = self._last_switch + self._config.profile_switch_interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            log.info("switching receiver to %s", profile_id)
            try:
                await conn.select_profile(profile_id, self._config.owrx_magic_key)
            finally:
                self._last_switch = time.monotonic()

    async def _external_change(self, sess: Session, conn: OwrxConnection, new_id: str) -> None:
        self._on_live(new_id)
        await asyncio.sleep(0.3)  # config arrives in parts; let center_freq settle
        stream = sess.stream
        if stream is None or sess.conn is not conn or conn.closed or conn.profile_id != new_id:
            return
        bm = stream.resolved.bookmark
        profile = next((p for p in self._profiles() if p.id == new_id), None)
        if profile is not None and profile.covers(bm.frequency):
            log.info("session %s retuning after band change to %s", sess.id, new_id)
            with contextlib.suppress(ReceiverError):
                await conn.tune(bm.modulation, bm.frequency)
            return
        stream.fail("Receiver was switched to another band")

    def _cancel_grace(self, sess: Session) -> None:
        if sess.grace is not None:
            sess.grace.cancel()
            sess.grace = None

    def _schedule_grace(self, sess: Session) -> None:
        self._cancel_grace(sess)
        if sess.conn is None:
            return
        if sess.conn.closed:
            sess.conn = None
            return
        loop = asyncio.get_running_loop()
        sess.grace = loop.call_later(
            self._config.grace_seconds, lambda: asyncio.ensure_future(self._grace_expired(sess))
        )

    async def _grace_expired(self, sess: Session) -> None:
        sess.grace = None
        if sess.stream is None and sess.conn is not None and not sess.setup_lock.locked():
            conn, sess.conn = sess.conn, None
            log.info("session %s idle; closing receiver connection", sess.id)
            await conn.close()

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            now = time.monotonic()
            for sid, sess in list(self.sessions.items()):
                if sess.conn is not None and sess.conn.closed and sess.stream is None:
                    sess.conn = None
                if (
                    sess.stream is None
                    and sess.conn is None
                    and not sess.setup_lock.locked()
                    and now - sess.last_activity > SESSION_IDLE_EXPIRY
                ):
                    del self.sessions[sid]
