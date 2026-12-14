"""Pinned stations (FR-023): per-bookmark page title and web app manifest."""
import json

import pytest

from simplesdr.app import create_app
from simplesdr.catalog import Bookmark
from simplesdr.config import Config

LOCAL_FM = Bookmark.make_id("Local FM", 98400000, "wfm")


@pytest.fixture
async def client(aiohttp_client, data_dir, tmp_path):
    # Receiver deliberately unreachable: pinning must not depend on it.
    cfg = Config(owrx_url="http://127.0.0.1:9", owrx_data_dir=data_dir, owrx_etc_dir=tmp_path / "none",
                 connect_timeout=1)
    return await aiohttp_client(create_app(cfg))


async def test_generic_manifest(client):
    resp = await client.get("/manifest.webmanifest")
    assert resp.status == 200
    assert resp.headers["Content-Type"].startswith("application/manifest+json")
    m = json.loads(await resp.text())
    assert m["name"] == "SimpleSdr"
    assert m["start_url"] == "./" and m["scope"] == "./"
    assert m["display"] == "standalone"
    assert m["icons"][0]["src"] == "static/icon.svg"


async def test_station_manifest(client):
    m = json.loads(await (await client.get(f"/manifest.webmanifest?play={LOCAL_FM}")).text())
    assert m["name"] == "Local FM" and m["short_name"] == "Local FM"
    assert m["start_url"] == f"./?play={LOCAL_FM}"
    assert m["id"] == f"./?play={LOCAL_FM}"  # separate app per pinned station
    assert m["scope"] == "./"


async def test_unknown_station_manifest_is_generic(client):
    m = json.loads(await (await client.get("/manifest.webmanifest?play=000000000000")).text())
    assert m["name"] == "SimpleSdr" and m["start_url"] == "./"


async def test_index_renders_station(client):
    html = await (await client.get(f"/?play={LOCAL_FM}")).text()
    assert "<title>Local FM · SimpleSdr</title>" in html
    assert f'href="manifest.webmanifest?play={LOCAL_FM}"' in html
    assert 'name="apple-mobile-web-app-title" content="Local FM"' in html
    assert 'href="/' not in html  # still relative only


async def test_index_generic(client):
    for url in ("/", "/?play=000000000000", "/?play=<script>"):
        html = await (await client.get(url)).text()
        assert "<title>SimpleSdr</title>" in html
        assert 'href="manifest.webmanifest"' in html
        assert "<script>\"" not in html and "&lt;script" not in html


async def test_station_name_is_escaped(aiohttp_client, tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "settings.json").write_text(json.dumps({"sdrs": {"r": {"name": "R", "profiles": {
        "p": {"name": "P", "center_freq": 100000000, "samp_rate": 2400000}}}}}))
    evil = '<b>"Rock" & Roll</b>'
    (d / "bookmarks.json").write_text(json.dumps([{"name": evil, "frequency": 100000000, "modulation": "wfm"}]))
    cfg = Config(owrx_url="http://127.0.0.1:9", owrx_data_dir=d, owrx_etc_dir=tmp_path / "none")
    client = await aiohttp_client(create_app(cfg))
    bid = Bookmark.make_id(evil, 100000000, "wfm")
    html = await (await client.get(f"/?play={bid}")).text()
    assert evil not in html
    assert "&lt;b&gt;&quot;Rock&quot; &amp; Roll&lt;/b&gt;" in html
    m = json.loads(await (await client.get(f"/manifest.webmanifest?play={bid}")).text())
    assert m["name"] == evil  # JSON carries it verbatim; the browser treats it as text
