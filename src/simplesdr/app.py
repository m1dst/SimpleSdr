"""HTTP interface (contracts/http-api.md). All routes are relative-path friendly."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path

import aiohttp
from aiohttp import web

from .catalog import Catalog, build_view
from .config import Config
from .owrx_client import ReceiverBusy, ReceiverError
from .sessions import SessionManager, Superseded
from .status_probe import ReceiverProbe

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
NO_STORE = {"Cache-Control": "no-store"}

CONFIG_KEY = web.AppKey("config", Config)
CATALOG_KEY = web.AppKey("catalog", Catalog)
PROBE_KEY = web.AppKey("probe", ReceiverProbe)
SESSIONS_KEY = web.AppKey("sessions", SessionManager)
HTTP_KEY = web.AppKey("http", aiohttp.ClientSession)


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status, headers=NO_STORE)


async def _catalog_data(app: web.Application):
    """(bookmarks, profiles, limited) from the data dir, or the websocket fallback."""
    catalog = app[CATALOG_KEY]
    if catalog.has_data_dir:
        return catalog.bookmarks, catalog.profiles, False
    bookmarks, profiles = await app[PROBE_KEY].fallback_catalog()
    return bookmarks, profiles, True


def _current_profile(app: web.Application) -> str | None:
    return app[SESSIONS_KEY].current_profile() or app[PROBE_KEY].state.current_profile


async def index(request: web.Request) -> web.StreamResponse:
    # Redirect "/prefix" to "/prefix/" is the proxy's job; we serve index for "/" only.
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def api_bookmarks(request: web.Request) -> web.Response:
    app = request.app
    probe = app[PROBE_KEY]
    state = await probe.refresh()
    if app[SESSIONS_KEY].live_connections():
        probe.note_live(app[SESSIONS_KEY].current_profile())
    bookmarks, profiles, limited = await _catalog_data(app)
    current = _current_profile(app)
    bands, unassigned, _ = build_view(bookmarks, profiles, current)
    message = state.message
    if limited and state.reachable:
        message = (
            "Showing only the receiver's current band. Mount OpenWebRX's data folder to see all bookmarks."
        )
    return web.json_response(
        {
            "receiver": {
                "reachable": state.reachable,
                "current_profile": current,
                "message": message,
                "limited": limited,
            },
            "bands": bands,
            "unassigned": unassigned,
        },
        headers=NO_STORE,
    )


async def stream_audio(request: web.Request) -> web.StreamResponse:
    app = request.app
    bookmark_id = request.match_info["bookmark_id"]
    session_id = request.query.get("session", "")
    manager = app[SESSIONS_KEY]
    if not manager.valid_id(session_id):
        return _error(400, "bad_session", "Missing or invalid session id")

    bookmarks, profiles, _ = await _catalog_data(app)
    _, _, index = build_view(bookmarks, profiles, _current_profile(app))
    resolved = index.get(bookmark_id)
    if resolved is None:
        return _error(404, "not_found", "Unknown bookmark")
    if not resolved.playable:
        return _error(409, resolved.unplayable_reason or "not_playable", "This bookmark cannot be played")

    try:
        stream = await manager.start(session_id, resolved)
    except Superseded:
        return _error(409, "superseded", "A newer selection replaced this one")
    except ReceiverBusy as exc:
        return _error(503, "receiver_busy", str(exc))
    except ReceiverError as exc:
        return _error(503, "receiver_unavailable", str(exc))

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "audio/mpeg",
            "Cache-Control": "no-cache, no-store",
            "X-Accel-Buffering": "no",
            "icy-name": resolved.bookmark.name.encode("ascii", "replace").decode(),
        },
    )
    try:
        await response.prepare(request)
        async for chunk in stream.chunks():
            await response.write(chunk)
    except (ConnectionResetError, aiohttp.ClientConnectionResetError, asyncio.CancelledError) as exc:
        log.debug("session %s: client went away (%s)", session_id, type(exc).__name__)
    finally:
        await manager.finish(stream)
        log.debug("session %s: stream finished, state=%s", session_id, stream.session.state)
    return response


async def get_session(request: web.Request) -> web.Response:
    sess = request.app[SESSIONS_KEY].get(request.match_info["session"])
    body = sess.to_json() if sess else {"state": "stopped", "bookmark_id": None, "message": None}
    return web.json_response(body, headers=NO_STORE)


async def delete_session(request: web.Request) -> web.Response:
    request.app[SESSIONS_KEY].stop(request.match_info["session"])
    return web.Response(status=204)


async def healthz(request: web.Request) -> web.Response:
    state = request.app[PROBE_KEY].state
    return web.json_response({"status": "ok", "receiver_reachable": state.reachable}, headers=NO_STORE)


async def _on_startup(app: web.Application) -> None:
    config = app[CONFIG_KEY]
    http = aiohttp.ClientSession()
    app[HTTP_KEY] = http
    probe = ReceiverProbe(http, config)
    app[PROBE_KEY] = probe
    catalog = app[CATALOG_KEY]

    def profiles():
        return catalog.profiles if catalog.has_data_dir else probe.fallback_profiles

    manager = SessionManager(http, config, profiles, on_live=probe.note_live)
    app[SESSIONS_KEY] = manager
    manager.start_cleanup()
    if not catalog.has_data_dir:
        log.warning(
            "OpenWebRX data dir %s not found; bookmarks limited to the receiver's current band",
            config.owrx_data_dir,
        )
    else:
        catalog.reload_if_changed()
    with contextlib.suppress(Exception):
        await probe.refresh(force=True)


async def _on_cleanup(app: web.Application) -> None:
    if SESSIONS_KEY in app:
        await app[SESSIONS_KEY].close()
    if HTTP_KEY in app:
        await app[HTTP_KEY].close()


def create_app(config: Config) -> web.Application:
    app = web.Application()
    app[CONFIG_KEY] = config
    app[CATALOG_KEY] = Catalog(config.owrx_data_dir, config.owrx_etc_dir)
    app.router.add_get("/", index)
    app.router.add_get("/api/bookmarks", api_bookmarks)
    app.router.add_get("/stream/{bookmark_id}", stream_audio)
    app.router.add_get("/api/sessions/{session}", get_session)
    app.router.add_delete("/api/sessions/{session}", delete_session)
    app.router.add_get("/healthz", healthz)
    app.router.add_static("/static/", STATIC_DIR, append_version=False)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app
