"""All bookmarks via OpenWebRX's admin login, for when its data folder can't be mounted.

OpenWebRX has no JSON endpoint for bookmarks. Its bookmark editor (`/settings/bookmarks`, login
required) renders every bookmark as a table row whose cells carry the raw values:

    <tr data-id="…">
        <td data-editor="name" data-value="Tower">Tower</td>
        <td data-editor="frequency" data-value="124500000" class="frequency">124.5 MHz</td>
        <td data-editor="modulation" data-value="am">AM</td>
        …

Same markup in OpenWebRX 1.x and OpenWebRX+ (Plus adds underlying/description/scan columns and
lists only bookmarks.json, not bookmarks.d). The credentials stay on this server: they are sent
only to OpenWebRX, never logged and never returned to the browser.
"""
from __future__ import annotations

import asyncio
import logging
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .config import Config

log = logging.getLogger(__name__)

CACHE_TTL = 5.0  # absorbs bursts; a page reload still shows edits (FR-014). Logins are reused.
RETRY_AFTER_ERROR = 30.0  # don't hammer the login after a failure
SESSION_COOKIE = "owrx-session"


class AdminLoginError(Exception):
    """Login or bookmark page failed; the message is safe to show to the user."""


class _BookmarkTable(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._row: dict | None = None
        self._name_text: list[str] | None = None  # collecting the name cell's text

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "tr":
            self._row = {} if "data-id" in a else None
            if self._row is not None:
                self.rows.append(self._row)
        elif tag == "td" and self._row is not None:
            field = a.get("data-editor")
            if field in ("name", "frequency", "modulation") and a.get("data-value") is not None:
                self._row[field] = a["data-value"]
            if field == "name":
                self._name_text = []

    def handle_data(self, data: str) -> None:
        if self._name_text is not None:
            self._name_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._name_text is not None and self._row is not None:
            # OpenWebRX doesn't escape the name inside data-value="…", so a name with a double
            # quote is cut short there; the cell text holds the whole name.
            text = "".join(self._name_text).strip()
            if text:
                self._row["name"] = text
            self._name_text = None


def parse_bookmark_table(html: str) -> list[dict]:
    """Raw bookmark dicts ({name, frequency, modulation}) from the editor page."""
    parser = _BookmarkTable()
    parser.feed(html)
    parser.close()
    return [row for row in parser.rows if {"name", "frequency", "modulation"} <= row.keys()]


def _url(config: Config, path: str) -> str:
    parts = urlsplit(config.owrx_url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + path, "", ""))


class AdminBookmarks:
    def __init__(self, http: aiohttp.ClientSession, config: Config) -> None:
        self._http = http
        self._config = config
        self._session: str = ""
        self._bookmarks: list[dict] | None = None
        self._fetched_at = float("-inf")
        self._failed_at = float("-inf")
        self.error: str | None = None
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self._config.owrx_admin_user)

    async def bookmarks(self) -> list[dict] | None:
        """Every bookmark, or None if the login or page failed (see .error)."""
        async with self._lock:
            now = time.monotonic()
            if self._bookmarks is not None and now - self._fetched_at < CACHE_TTL:
                return self._bookmarks
            if self.error and now - self._failed_at < RETRY_AFTER_ERROR:
                return self._bookmarks  # last good list, if any
            try:
                rows = await self._fetch()
            except AdminLoginError as exc:
                if self.error != str(exc):
                    log.warning("OpenWebRX admin login: %s", exc)
                self.error = str(exc)
                self._failed_at = now
                return self._bookmarks
            if self.error or self._bookmarks is None:
                log.info("read %d bookmarks from OpenWebRX's bookmark editor", len(rows))
            self.error = None
            self._bookmarks = rows
            self._fetched_at = now
            return rows

    async def _fetch(self) -> list[dict]:
        if self._session:
            page = await self._get_page()
            if page is not None:
                return parse_bookmark_table(page)
        await self._login()
        page = await self._get_page()
        if page is None:
            raise AdminLoginError("OpenWebRX accepted the login but refused the bookmark editor")
        return parse_bookmark_table(page)

    async def _login(self) -> None:
        self._session = ""
        form = {"user": self._config.owrx_admin_user, "password": self._config.owrx_admin_password}
        try:
            async with self._http.post(
                _url(self._config, "/login"),
                params={"ref": "settings/bookmarks"},  # 1.x fails with HTTP 500 on a bad login without it
                data=form,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 403:
                    raise AdminLoginError(
                        "OpenWebRX refused the login from this address "
                        "(OpenWebRX+: allow remote configuration, or connect from the local network)"
                    )
                cookie = resp.cookies.get(SESSION_COOKIE)
                location = resp.headers.get("Location", "")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            raise AdminLoginError(f"cannot reach OpenWebRX to log in ({exc.__class__.__name__})") from exc
        if cookie is None or not cookie.value:
            raise AdminLoginError("OpenWebRX rejected the admin user name or password")
        if "pwchange" in location:
            raise AdminLoginError("the OpenWebRX admin user must change its password first")
        self._session = cookie.value

    async def _get_page(self) -> str | None:
        """The editor HTML, or None when the session is not (or no longer) valid."""
        try:
            async with self._http.get(
                _url(self._config, "/settings/bookmarks"),
                # with this header OpenWebRX answers 403 instead of redirecting to the login page
                headers={"Cookie": f"{SESSION_COOKIE}={self._session}", "X-Requested-With": "XMLHttpRequest"},
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status in (301, 302, 303, 307, 401, 403):
                    self._session = ""
                    return None
                if resp.status != 200:
                    raise AdminLoginError(f"OpenWebRX bookmark editor answered HTTP {resp.status}")
                return await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            raise AdminLoginError(f"cannot reach OpenWebRX's bookmark editor ({exc.__class__.__name__})") from exc
