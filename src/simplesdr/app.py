"""HTTP interface (contracts/http-api.md). All routes are relative-path friendly."""
from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import re
from pathlib import Path

import aiohttp
from aiohttp import web

from .admin_source import AdminBookmarks
from .catalog import Bookmark, Catalog, build_view, merge_bookmarks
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
ADMIN_KEY = web.AppKey("admin", AdminBookmarks)
SESSIONS_KEY = web.AppKey("sessions", SessionManager)
HTTP_KEY = web.AppKey("http", aiohttp.ClientSession)


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status, headers=NO_STORE)


async def _catalog_data(app: web.Application):
    """(bookmarks, profiles, limited): from the data dir; else every bookmark via the admin login
    (bands from status.json); else only the current band's bookmarks over the websocket."""
    catalog = app[CATALOG_KEY]
    if catalog.has_data_dir:
        return catalog.bookmarks, catalog.profiles, False
    bookmarks, profiles = await app[PROBE_KEY].fallback_catalog()
    admin = app[ADMIN_KEY]
    if admin.enabled:
        rows = await admin.bookmarks()
        if rows is not None:
            return merge_bookmarks([rows]), profiles, False
    return bookmarks, profiles, True


def _current_profile(app: web.Application) -> str | None:
    return app[SESSIONS_KEY].current_profile() or app[PROBE_KEY].state.current_profile


BOOKMARK_ID = re.compile(r"^[0-9a-f]{12}$")
APP_NAME = "SimpleSdr"
_GENERIC_TITLE = f"<title>{APP_NAME}</title>"
_GENERIC_MANIFEST_LINK = 'href="manifest.webmanifest"'
_GENERIC_APPLE_TITLE = f'name="apple-mobile-web-app-title" content="{APP_NAME}"'


async def _pinned_bookmark(request: web.Request) -> Bookmark | None:
    """The bookmark named by ?play= (FR-023), if it exists."""
    bookmark_id = request.query.get("play", "")
    if not BOOKMARK_ID.match(bookmark_id):
        return None
    bookmarks, _, _ = await _catalog_data(request.app)
    return next((b for b in bookmarks if b.id == bookmark_id), None)


async def index(request: web.Request) -> web.StreamResponse:
    # Redirect "/prefix" to "/prefix/" is the proxy's job; we serve index for "/" only.
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    bm = await _pinned_bookmark(request)
    if bm is not None:
        # Home-screen shortcut gets the station's name and reopens ?play=<id>.
        name = html.escape(bm.name, quote=True)
        page = (
            page.replace(_GENERIC_TITLE, f"<title>{name} · {APP_NAME}</title>")
            .replace(_GENERIC_MANIFEST_LINK, f'href="manifest.webmanifest?play={bm.id}"')
            .replace(_GENERIC_APPLE_TITLE, f'name="apple-mobile-web-app-title" content="{name}"')
        )
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-cache"})


async def manifest(request: web.Request) -> web.Response:
    bm = await _pinned_bookmark(request)
    body = {
        "name": APP_NAME,
        "short_name": APP_NAME,
        "description": "Tap a bookmark, hear your OpenWebRX receiver.",
        "id": "./",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#131210",
        "theme_color": "#131210",
        "icons": [{"src": "static/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
    }
    if bm is not None:
        body.update({
            "name": bm.name,
            "short_name": bm.name,
            "description": f"{bm.name} on SimpleSdr",
            "id": f"./?play={bm.id}",
            "start_url": f"./?play={bm.id}",
        })
    return web.Response(
        text=json.dumps(body, ensure_ascii=False),
        content_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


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
    admin = app[ADMIN_KEY]
    if limited and state.reachable:
        if admin.enabled and admin.error:
            message = f"Showing only the receiver's current band: {admin.error}."
        else:
            message = (
                "Showing only the receiver's current band. Mount OpenWebRX's data folder, "
                "or set OWRX_ADMIN_USER and OWRX_ADMIN_PASSWORD, to see all bookmarks."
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
    app[ADMIN_KEY] = AdminBookmarks(http, config)
    catalog = app[CATALOG_KEY]

    def profiles():
        return catalog.profiles if catalog.has_data_dir else probe.fallback_profiles

    manager = SessionManager(http, config, profiles, on_live=probe.note_live)
    app[SESSIONS_KEY] = manager
    manager.start_cleanup()
    if not catalog.has_data_dir and config.owrx_admin_user:
        log.info(
            "OpenWebRX data dir %s not found; reading bookmarks through the admin login (user %s)",
            config.owrx_data_dir, config.owrx_admin_user,
        )
    elif not catalog.has_data_dir:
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
    app.router.add_get("/manifest.webmanifest", manifest)
    app.router.add_get("/api/bookmarks", api_bookmarks)
    app.router.add_get("/stream/{bookmark_id}", stream_audio)
    app.router.add_get("/api/sessions/{session}", get_session)
    app.router.add_delete("/api/sessions/{session}", delete_session)
    app.router.add_get("/healthz", healthz)
    app.router.add_static("/static/", STATIC_DIR, append_version=False)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app
