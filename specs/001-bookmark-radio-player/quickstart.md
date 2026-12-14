# Quickstart & Validation: Bookmark Radio Player

This guide shows how to run SimpleSdr and check that each user story works. The interfaces are in
[contracts/http-api.md](./contracts/http-api.md) and the design reasoning is in
[research.md](./research.md).

## Prerequisites

- A Raspberry Pi (arm64 or armv7) with Docker. Portainer is optional.
- OpenWebRX or OpenWebRX+ reachable from the Pi, with at least two bookmarks in **different**
  bands (profiles).
- To get bookmarks for every band, the host path of OpenWebRX's data dir, usually
  `/var/lib/openwebrx`, or the Docker volume that holds it.
- Optional: Caddy on the host (already installed), and a Cloudflare account with a tunnel.

## A. Automated checks (no receiver needed)

```bash
pip install -e ".[test]"
pytest                      # unit: ADPCM decode, bookmark/profile parsing, coverage
                            # integration: fake OpenWebRX server → MP3 stream, profile switch,
                            # backoff, grace-period reuse, disconnect cleanup
docker buildx build --platform linux/arm64,linux/arm/v7,linux/amd64 .
```

Expected: all tests pass and the image builds for all three platforms.

### A2. Hands-on UI check with demo mode (no receiver needed)

```bash
python -m simplesdr.demo          # or: docker run --rm -p 8080:8080 ghcr.io/m1dst/simplesdr python -m simplesdr.demo
```

It serves the real app against the same fake OpenWebRX the tests use (`simplesdr.demo.FakeReceiver`),
with demo bookmarks in three bands, one ACARS entry (no audio), and one outside every band. Open the
printed LAN address on a phone and run the section C checks. Expected: every playable station
plays its own steady tone; switching between FM, Air and 2m changes the band without a reconnect.

## B. Run on the Pi

**Plain Docker.** Copy `stack.env.example` to `.env` and set `OWRX_URL` and
`OWRX_DATA_HOST_PATH`. Then run `docker compose up -d`.

**Portainer.**
1. Go to Stacks → Add stack.
2. Either paste `docker-compose.yml` into the web editor, or choose Repository and point it at this
   Git repo.
3. Add the variables from `stack.env.example` under Environment variables.
4. Deploy.

Expected:
- The container shows **healthy**.
- `curl http://<pi>:8080/healthz` returns `{"status":"ok",...}`.
- `docker logs simplesdr` shows the counts it loaded, e.g. "loaded N bookmarks, M profiles".

## C. Manual checks per user story (phone on home Wi-Fi)

| # | Story | Steps | Expected |
|---|---|---|---|
| C1 | US1 | Open `http://<pi>:8080` on the phone | Bookmarks are grouped by band, with name, frequency and mode. No sideways scrolling at 360 px. |
| C2 | US1 | Tap a bookmark in the current band | It shows "connecting", then "playing", within 5 s, and the audio is heard. |
| C3 | US1 / FR-015 | Tap a bookmark in a **different** band | The receiver switches band and audio plays within about 8 s. The OpenWebRX web UI also shows the new band. |
| C4 | US1 | Tap another bookmark while one is playing | The first stops and the second plays, with no overlap. |
| C5 | US2 | Tap Stop, then change the volume while playing | Audio stops within 1 s. The volume changes how loud it is. |
| C6 | US3 | Start a station, lock the phone for 5 minutes | Audio continues. The lock screen shows the bookmark name, and Pause stops it. |
| C7 | US3 | Switch to another app, then come back | Audio continued and the UI still shows "playing". |
| C8 | Edge | Stop OpenWebRX, then reload the page | The page shows "Receiver offline". When OpenWebRX restarts, the list recovers without a reload. |
| C9 | Edge | In the OpenWebRX UI, switch band while SimpleSdr plays a bookmark from the old band | SimpleSdr stops and says the receiver was switched to another band. |
| C10 | FR-013 | Stop playback, wait 20 s, then check the OpenWebRX client count | SimpleSdr has no client connected. The SDR stops if nobody else is using it. |
| C11 | Plus only | Play a broadcast-FM (`bcfm`) bookmark on OpenWebRX+ | Clean mono audio. This verifies the unverified stereo ADPCM layout (research R4). |
| C12 | US4 | Type a name fragment, then a frequency (e.g. `145.5`), then two words (`fm 98`), then nonsense | The list narrows each time. Bands without matches disappear. Nonsense shows "No bookmarks match" with a Clear button. |
| C13 | US5 | Play a station, tap 📌, then follow the shown steps (iOS: Share → Add to Home Screen; Android: ⋮ → Add to Home screen / Install) | The new home-screen icon has the station's name. Pin a second station: you get a second, separate icon. |
| C14 | US5 | Fully close the browser and open the pinned icon (repeat with the receiver tuned to another band) | Android: the station starts on its own (band switches if needed). iOS: one "Tap to listen" button appears, and one tap plays it. Never a silent "playing". |

## D. Behind Caddy (host install)

1. Add one of the site blocks from `deploy/caddy/Caddyfile.example` to `/etc/caddy/Caddyfile`:
   - its own hostname, or
   - the `/radio/` path prefix.
   To require a password, add the `basic_auth` block. Generate the hash with
   `caddy hash-password`.
2. Run `sudo systemctl reload caddy`.
3. Repeat checks C1–C6 at `https://radio.example.com/`, or at `https://<host>/radio/`.

Expected: everything works as it does on the LAN. Audio starts just as quickly, which shows that
`flush_interval -1` is stopping Caddy from buffering the stream.

Notes:
- To force all access through Caddy, set `SIMPLESDR_BIND=127.0.0.1`.
- iOS home-screen web apps may not re-prompt for basic auth. If that happens, use the page in
  Safari, or use Cloudflare Access.

## E. Through Cloudflare Tunnel

1. In Cloudflare Zero Trust, go to Networks → Tunnels and create a tunnel. Copy its token.
2. Add a public hostname, e.g. `radio.example.com`, pointing to `http://host.docker.internal:8080`.
   Pointing it at Caddy instead also works.
3. Under Access → Applications, add a self-hosted application for that hostname with a policy
   such as "emails ending in …" or "one-time PIN".
4. Deploy `deploy/cloudflared/docker-compose.cloudflared.yml` as a second Portainer stack, with
   `TUNNEL_TOKEN` set.
5. Repeat checks C1–C6 over mobile data, with Wi-Fi off.

Expected:
- The Access login appears once, then everything works as on the LAN.
- The stream plays for at least 30 minutes (SC-003).

Note: Cloudflare's terms limit serving large amounts of audio and video on non-media plans. One
personal low-bitrate listener is small, but if in doubt use Caddy or a VPN.

## F. Resource check (constitution III)

While one wide-FM stream plays, run `docker stats simplesdr` on a Pi 4.

Expected: under 25 % of one core and under 150 MB of memory.
