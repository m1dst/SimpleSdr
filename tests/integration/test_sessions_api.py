import asyncio

from tests.integration.test_http_contract import LOCAL_FM, SID, TOWER, make_client, read_audio  # noqa: F401


async def session_state(client, sid=SID):
    return await (await client.get(f"/api/sessions/{sid}")).json()


async def wait_until(predicate, timeout=5.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if await predicate():
            return True
        await asyncio.sleep(0.1)
    return False


async def test_unknown_session_is_stopped(make_client):
    client = await make_client()
    assert await session_state(client, "neverseen123") == {"state": "stopped", "bookmark_id": None, "message": None}


async def test_delete_ends_stream_idempotent(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(resp)
    assert (await session_state(client))["state"] == "playing"
    for _ in range(2):
        r = await client.delete(f"/api/sessions/{SID}")
        assert r.status == 204
    await asyncio.wait_for(resp.content.read(), 5)
    assert resp.content.at_eof()
    assert (await session_state(client))["state"] == "stopped"


async def test_connection_closed_after_grace(make_client, fake_receiver):
    client = await make_client(grace_seconds=0.5)
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(resp)
    assert len(fake_receiver.clients) == 1
    await client.delete(f"/api/sessions/{SID}")

    async def no_clients():
        return len(fake_receiver.clients) == 0

    assert await wait_until(no_clients, 5)  # FR-013


async def test_client_disconnect_cleans_up(make_client, fake_receiver):
    client = await make_client(grace_seconds=0.2)
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(resp)
    resp.close()  # browser goes away without DELETE

    async def released():
        return (await session_state(client))["state"] == "stopped" and not fake_receiver.clients

    assert await wait_until(released, 8)


async def test_receiver_drop_reports_error(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(resp)
    await fake_receiver.drop_all()
    await asyncio.wait_for(resp.content.read(), 5)

    async def errored():
        return (await session_state(client))["state"] == "error"

    assert await wait_until(errored)
    assert "lost" in (await session_state(client))["message"].lower()


async def test_external_band_switch_stops_uncovered(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{LOCAL_FM}?session={SID}")
    await read_audio(resp)
    await fake_receiver.broadcast_profile("rtl|air")  # someone else retunes the SDR
    await asyncio.wait_for(resp.content.read(), 5)
    state = await session_state(client)
    assert state["state"] == "error"
    assert "another band" in state["message"]


async def test_reconnects_after_lost_connection(make_client, fake_receiver):
    client = await make_client()
    resp = await client.get(f"/stream/{TOWER}?session={SID}")
    await read_audio(resp)
    await fake_receiver.drop_all()
    await asyncio.wait_for(resp.content.read(), 5)
    resp2 = await client.get(f"/stream/{TOWER}?session={SID}")
    assert resp2.status == 200
    await read_audio(resp2)
    assert fake_receiver.connects == 2
    resp2.close()
