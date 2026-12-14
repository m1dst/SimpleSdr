"""contracts/http-api.md end to end against the fake receiver (no real SDR needed)."""
import asyncio
import json

import pytest

from simplesdr.app import create_app
from simplesdr.catalog import Bookmark
from simplesdr.config import Config

SID = "testsession01"


def bid(name, freq, mod):
    return Bookmark.make_id(name, freq, mod)


LOCAL_FM = bid("Local FM", 98400000, "wfm")
TOWER = bid("Tower", 124500000, "am")
PACKET = bid("Packet", 124800000, "packet")


@pytest.fixture
def make_client(aiohttp_client, fake_receiver, data_dir, encoder_path):
    async def factory(**overrides):
        cfg = Config(
            owrx_url=fake_receiver.url,
            owrx_data_dir=data_dir,
            owrx_etc_dir=data_dir / "none",
            encoder_path=encoder_path,
            grace_seconds=overrides.pop("grace_seconds", 0.5),
            connect_timeout=3,
            no_audio_timeout=overrides.pop("no_audio_timeout", 3),
            profile_switch_interval=0,
            **overrides,
        )
        return await aiohttp_client(create_app(cfg))

    return factory


async def read_audio(resp, min_bytes=4096, timeout=10):
    got = b""
    async def _read():
        nonlocal got
        while len(got) < min_bytes:
            chunk = await resp.content.read(4096)
            if not chunk:
                break
            got += chunk
    await asyncio.wait_for(_read(), timeout)
    return got


def looks_like_mp3(data: bytes) -> bool:
    return data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)


async def test_index_and_static(make_client):
    client = await make_client()
    resp = await client.get("/")
    assert resp.status == 200
    html = await resp.text()
    assert 'src="static/app.js"' in html and 'href="/' not in html  # relative URLs only


async def test_bookmarks_shape(make_client):
    client = await make_client()
    resp = await client.get("/api/bookmarks")
    assert resp.status == 200
    assert resp.headers["Cache-Control"] == "no-store"
    body = await resp.json()
    assert body["receiver"]["reachable"] is True
    assert body["receiver"]["limited"] is False
    assert {b["profile"] for b in body["bands"]} == {"rtl|fm", "rtl|air"}
    first = body["bands"][0]["bookmarks"][0]
    assert set(first) >= {"id", "name", "frequency", "modulation", "playable", "unplayable_reason"}
    assert body["unassigned"][0]["unplayable_reason"] == "not_covered"


async def test_stream_errors(make_client, fake_receiver):
    client = await make_client()
    assert (await client.get(f"/stream/{LOCAL_FM}")).status == 400
    assert (await client.get(f"/stream/doesnotexist?session={SID}")).status == 404
    resp = await client.get(f"/stream/{PACKET}?session={SID}")
    assert resp.status == 409 and (await resp.json())["error"] == "unsupported_mode"
    fake_receiver.full = True
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    assert resp.status == 503
    assert "Too many clients" in (await resp.json())["message"]


async def test_stream_plays_mp3(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "audio/mpeg"
    assert "no-store" in resp.headers["Cache-Control"]
    assert resp.headers["X-Accel-Buffering"] == "no"
    data = await read_audio(resp)
    assert looks_like_mp3(data)
    dsp = [m["params"] for m in fake_receiver.messages("dspcontrol") if "params" in m][-1]
    assert dsp == {"mod": "wfm", "offset_freq": 400000, "squelch_level": -150, "low_cut": -75000, "high_cut": 75000}
    assert not fake_receiver.messages("selectprofile")  # already on the right band
    state = await (await client.get(f"/api/sessions/{SID}")).json()
    assert state["state"] == "playing" and state["bookmark_id"] == LOCAL_FM
    resp.close()


async def test_uncompressed_audio(make_client, fake_receiver):
    fake_receiver.compression = "none"
    client = await make_client()
    resp = await client.get(f"/stream/{TOWER}?session={SID}")
    assert resp.status == 200
    assert looks_like_mp3(await read_audio(resp))
    resp.close()


async def test_band_switch(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{TOWER}?session={SID}")
    assert resp.status == 200
    assert fake_receiver.messages("selectprofile")[-1]["params"] == {"profile": "rtl|air"}
    dsp = [m["params"] for m in fake_receiver.messages("dspcontrol") if "params" in m][-1]
    assert dsp["mod"] == "am" and dsp["offset_freq"] == 124500000 - 125000000
    await read_audio(resp)
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["current_profile"] == "rtl|air"
    resp.close()


async def test_locked_profile_needs_key(make_client, fake_receiver):
    fake_receiver.locked.add("rtl|air")
    client = await make_client()
    resp = await client.get(f"/stream/{TOWER}?session={SID}")
    assert resp.status == 503
    assert "band" in (await resp.json())["message"]
    client2 = await make_client(owrx_magic_key="memagic")
    resp = await client2.get(f"/stream/{TOWER}?session=othersession")
    assert resp.status == 200
    resp.close()


async def test_new_stream_replaces_previous_and_reuses_connection(make_client, fake_receiver):
    client = await make_client()
    first = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(first)
    second = await client.get(f"/stream/{TOWER}?session={SID}")
    assert second.status == 200
    # first stream ends (FR-004)
    rest = await asyncio.wait_for(first.content.read(), 5)
    assert isinstance(rest, bytes)
    assert first.content.at_eof()
    await read_audio(second)
    assert fake_receiver.connects == 1  # one websocket per session (research R5)
    second.close()


async def test_no_audio_reports_error(make_client, fake_receiver):
    fake_receiver.silent = True
    client = await make_client(no_audio_timeout=1)
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    assert resp.status == 503
    state = await (await client.get(f"/api/sessions/{SID}")).json()
    assert state["state"] == "error" and "No audio" in state["message"]


async def test_receiver_unreachable(aiohttp_client, data_dir, encoder_path, unused_tcp_port):
    cfg = Config(owrx_url=f"http://127.0.0.1:{unused_tcp_port}", owrx_data_dir=data_dir,
                 encoder_path=encoder_path, connect_timeout=2)
    client = await aiohttp_client(create_app(cfg))
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["reachable"] is False
    assert body["receiver"]["message"]
    assert body["bands"]  # bookmarks still listed from the data dir
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    assert resp.status == 503
    health = await (await client.get("/healthz")).json()
    assert health == {"status": "ok", "receiver_reachable": False}


async def test_fallback_without_data_dir(aiohttp_client, fake_receiver, tmp_path, encoder_path):
    cfg = Config(owrx_url=fake_receiver.url, owrx_data_dir=tmp_path / "missing",
                 owrx_etc_dir=tmp_path / "missing", encoder_path=encoder_path, connect_timeout=3)
    client = await aiohttp_client(create_app(cfg))
    body = await (await client.get("/api/bookmarks")).json()
    assert body["receiver"]["limited"] is True
    names = [b["name"] for band in body["bands"] for b in band["bookmarks"]]
    assert names == ["Live FM"]
    assert body["receiver"]["current_profile"] == "rtl|fm"


async def test_long_stream_keeps_flowing(make_client):
    """US3 regression (T023): stream stays alive and keeps delivering for a long time."""
    client = await make_client()
    resp = await client.get(f"/stream/{TOWER}?session={SID}")
    total = 0
    loop = asyncio.get_running_loop()
    start = loop.time()
    while loop.time() - start < 6:
        chunk = await asyncio.wait_for(resp.content.read(4096), 3)
        assert chunk
        total += len(chunk)
    # 6 s of 96 kbps MP3 ≈ 72 kB; allow startup slack
    assert total > 40_000
    resp.close()
