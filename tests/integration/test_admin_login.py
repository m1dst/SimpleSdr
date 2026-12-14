"""All bookmarks through OpenWebRX's admin login when the data dir isn't mounted."""
import pytest

from simplesdr import admin_source
from simplesdr.app import create_app
from simplesdr.catalog import Bookmark
from simplesdr.config import Config
from tests.conftest import BOOKMARKS, SETTINGS, FakeReceiver

VALID = sorted(b["name"] for b in BOOKMARKS if b["name"])
TOWER = Bookmark.make_id("Tower", 124500000, "am")


@pytest.fixture
async def rx(aiohttp_server):
    receiver = FakeReceiver(SETTINGS, BOOKMARKS, profile="rtl|fm")
    server = await aiohttp_server(receiver.make_app())
    receiver.url = str(server.make_url("")).rstrip("/")
    yield receiver
    await receiver.drop_all()


@pytest.fixture
def make_client(aiohttp_client, rx, tmp_path, encoder_path):
    async def factory(user="admin", password="secret", data_dir=None):
        cfg = Config(
            owrx_url=rx.url,
            owrx_data_dir=data_dir or tmp_path / "missing",
            owrx_etc_dir=tmp_path / "missing",
            owrx_admin_user=user,
            owrx_admin_password=password,
            encoder_path=encoder_path,
            connect_timeout=3,
        )
        return await aiohttp_client(create_app(cfg))
    return factory


def names(body):
    found = [b["name"] for band in body["bands"] for b in band["bookmarks"]]
    return sorted(found + [b["name"] for b in body.get("unassigned") or []])


async def test_lists_every_band_via_login(make_client, rx):
    client = await make_client()
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is False
    assert body["receiver"]["message"] is None
    assert names(body) == VALID
    air = next(band for band in body["bands"] if band["profile"] == "rtl|air")
    tower = next(b for b in air["bookmarks"] if b["id"] == TOWER)
    assert tower["playable"] is True
    assert rx.logins == 1
    # cached: no second login or page fetch storm
    await client.get("/api/bookmarks")
    assert rx.logins == 1


async def test_bands_with_plus_message_order(make_client, rx):
    # OpenWebRX+ sends `bookmarks` before `profiles`; the band list must still be complete
    rx.plus_order = True
    client = await make_client()
    body = await (await client.get("/api/bookmarks")).json()
    assert {band["profile"] for band in body["bands"]} == {"rtl|fm", "rtl|air"}
    assert names(body) == VALID


async def test_plays_a_bookmark_from_another_band(make_client, rx):
    client = await make_client()
    await client.get("/api/bookmarks")
    resp = await client.get(f"/stream/{TOWER}?session=adminsession1")
    assert resp.status == 200
    assert len(await resp.content.read(2000)) > 0
    resp.close()
    assert rx.profile == "rtl|air"


async def test_password_never_reaches_the_browser(make_client):
    client = await make_client(password="hunter2-secret")
    for path in ("/", "/api/bookmarks", "/manifest.webmanifest", f"/?play={TOWER}", "/healthz"):
        text = await (await client.get(path)).text()
        assert "hunter2" not in text, path


async def test_wrong_password_falls_back_to_current_band(make_client, rx):
    client = await make_client(password="wrong")
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is True
    assert "user name or password" in body["receiver"]["message"]
    assert names(body) == ["Classic FM", "Local FM"]  # what the websocket sends for the FM band
    assert rx.logins == 0


async def test_plus_refusing_remote_login(make_client, rx):
    rx.remote_config = False
    client = await make_client()
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is True
    assert "refused the login" in body["receiver"]["message"]


async def test_plus_table_layout(make_client, rx):
    rx.admin_style = "plus"
    client = await make_client()
    body = await (await client.get("/api/bookmarks")).json()
    assert names(body) == VALID


async def test_logs_in_again_after_session_expiry(make_client, rx, monkeypatch):
    monkeypatch.setattr(admin_source, "CACHE_TTL", 0.0)
    client = await make_client()
    await client.get("/api/bookmarks")
    rx.sessions.clear()  # OpenWebRX restarted or the 6 h session expired
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is False and names(body) == VALID
    assert rx.logins == 2


async def test_data_dir_wins_over_login(make_client, rx, data_dir):
    client = await make_client(data_dir=data_dir)
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is False
    assert rx.logins == 0
