# Research: Bookmark Radio Player

Sources: OpenWebRX upstream (`jketterl/openwebrx` develop @ 640c5b0), OpenWebRX+
(`luarvique/openwebrx` master @ 7f7a62f) and `jketterl/csdr` develop, read from source on
2026-12-14. File paths below are relative to those repositories. "Plus" = OpenWebRX+.

---

## R1. Where the full bookmark list comes from

**Decision**: Read bookmark files from OpenWebRX's data directories, mounted **read-only** into the
container:

- `{OWRX_DATA_DIR}/bookmarks.json` (upstream and Plus; default host path `/var/lib/openwebrx`).
- Plus only: also merge `{OWRX_ETC_DIR}/bookmarks.d/**/*.json` first, with the data-dir file applied
  last and overriding duplicates, matching Plus's own order.

Format: `[{"name": str, "frequency": int Hz, "modulation": str, ...}]`. Plus adds `underlying`,
`description` and `scannable`; SimpleSdr ignores fields it doesn't use.

Files are re-read when their modification time changes (checked on each `api/bookmarks` request),
which satisfies FR-014 with no polling.

**Fallback** (data dir not mounted, e.g. OpenWebRX on another machine): show the bookmarks
OpenWebRX sends over the websocket for the **current band only**. The UI says that the list is
limited and how to mount the data dir.

**Rationale**: OpenWebRX has no unauthenticated HTTP endpoint for bookmarks
(`/settings/bookmarks` requires login). Over the websocket it only sends bookmarks within
`center_freq ± samp_rate/2` of the current profile (`owrx/connection.py` sendBookmarks).

**Second fallback, added later (FR-024)**: if `OWRX_ADMIN_USER`/`OWRX_ADMIN_PASSWORD` are set,
log in (`POST /login?ref=settings/bookmarks`, form `user`/`password`, session cookie
`owrx-session`) and parse the bookmark editor (`GET /settings/bookmarks` with
`X-Requested-With: XMLHttpRequest`, so an expired session answers 403 instead of redirecting).
Each row is `<tr data-id>` with `<td data-editor="name|frequency|modulation" data-value=…>`, the
same in 1.x and Plus (Plus adds columns and lists only `bookmarks.json`, not `bookmarks.d`; Plus
also refuses logins from non-private addresses unless `allow_remote_config`). Band coverage still
comes from `status.json` + the websocket profile list. This was first rejected as a breach of the
constitution's credential rule, but that rule only forbids exposing the credentials to the
browser; server-side use is allowed. The user chose it for OpenWebRX on another machine, accepting
that an OpenWebRX update could change the page.

**Alternatives rejected**:
- Cycling through every profile over the websocket to collect each band's bookmarks. It retunes the
  SDR for everyone, and on Plus it **triggers the bot ban** (see R5).

## R2. Each band's coverage (profile id → frequency range)

**Decision**: Read `{OWRX_DATA_DIR}/settings.json` and use
`sdrs.<sdr_id>.profiles.<profile_id>.{name, center_freq, samp_rate}`.
- A profile covers `center_freq ± samp_rate/2`, minus a 2 % margin at each edge, where the
  filter roll-off sits.
- Only the `sdrs` subtree is parsed. Nothing else from settings.json is kept in memory or sent to
  the browser, because the file can hold other secrets.

**Fallback**:
- Combine the unauthenticated `GET {OWRX_URL}/status.json` (gives `name`, `center_freq` and
  `sample_rate` per profile, but no IDs) with the websocket `profiles` message (gives the
  `"sdr|profile"` ids and the name `"<SDR name> <profile name>"`).
- Match the two by name and order. This matching is inferred from the code and has not been
  tested on a live receiver.
- This fallback also covers installs that use the legacy `config_webrx.py`.

**Rationale**: settings.json is the authoritative store (`owrx/config/dynamic.py`), and the data
dir is already mounted for R1.

## R3. Receiving audio from OpenWebRX

**Decision**: Each listening session holds **one websocket client connection** to
`{OWRX_URL}/ws/` and speaks the same protocol as the browser client.

1. **Handshake**: send the text `SERVER DE CLIENT client=openwebrx.js type=receiver`.
   - The server replies `CLIENT DE SERVER server=openwebrx version=…`.
   - If it then sends `{"type":"backoff"}`, the server is full or has banned the client. Report
     **503** with the reason.
2. **Connection properties**: send
   `{"type":"connectionproperties","params":{"output_rate":12000,"hd_output_rate":48000}}`.
3. **Wait for the first `config` message.** It carries `center_freq`, `samp_rate`, `sdr_id`,
   `profile_id` and `audio_compression`. Config arrives in partial updates, so merge them.
4. **Switch band if needed.** If the bookmark is not in the current profile, send
   `{"type":"selectprofile","params":{"profile":"<sdr>|<profile>"[, "key":OWRX_MAGIC_KEY]}}`.
   Then wait for a `config` with the new `profile_id` and `center_freq` (timeout 10 s).
5. **Tune and start.** Send `dspcontrol` with **only** the allowed keys, because any unknown key
   makes the server drop the whole message:
   `{"mod", "offset_freq": freq - center_freq, "low_cut", "high_cut", "squelch_level": -150}`.
   Then send `{"type":"dspcontrol","action":"start"}`.
   - After any SDR or profile change, the DSP is recreated and not started, so always resend the
     full params and then start.
6. **Read binary frames** (first byte = channel):
   - `0x02` audio at 12 kHz.
   - `0x04` HD audio at 48 kHz: `wfm`, and `dab` upstream.
   - `0x06` HD stereo (Plus: `bcfm`, `drm`, `dab`, `hdr`).
   - Ignore `0x01` and `0x03` (FFT). They cannot be turned off; this costs LAN bandwidth only.
7. **No application keepalive.** The websocket library answers the server's pings automatically.

**Filter defaults per mode** (from `htdocs/lib/Demodulator.js`):

| Mode | low_cut | high_cut |
|---|---|---|
| am | -4000 | 4000 |
| sam | -4000 | 4000 |
| nfm | -4000 | 4000 |
| wfm | -80000 | 80000 |
| usb | 300 | 3000 |
| lsb | -3000 | -300 |
| cw | 700 | 900 |

Other modes use the browser defaults table, ported into a single module.

**Playable modes**:
- Analog voice and broadcast: `am, sam, nfm, wfm, usb, lsb, cw`.
- Plus broadcast stereo: `bcfm, drm`, downmixed to mono.
- Digital voice: `dmr, dstar, nxdn, ysf, m17, freedv`. These produce audio but need OpenWebRX's
  decoders; they are marked playable and the stream reports an error if no audio arrives within
  10 s.
- Data modes such as `ft8, wspr, packet, pocsag, js8` are **unsupported_mode**.

**Alternatives rejected**: Playing OpenWebRX's own receiver page in an iframe or WebView. It
doesn't meet the simple-list UI requirement and doesn't allow lock-screen playback.

## R4. Audio decoding (OpenWebRX → PCM)

**Decision**: Implement a pure-Python IMA ADPCM decoder with OpenWebRX's SYNC framing. It is
the format's reference implementation and is unit-tested.

- **Compression is set by the server only.** It comes from `audio_compression` (default
  `adpcm`), which the client reads from `config`. With `none`, frames are raw int16 LE.
- **SYNC framing** (from `csdr/src/lib/adpcm.cpp`, AdpcmEncoder with sync=true):
  - Each block is `"SYNC"`, then int16 LE stepIndex, then int16 LE predictor, then 1001 data bytes
    (2002 samples).
  - Each byte holds two samples, low nibble first.
- **Blocks are not aligned to websocket frames.** Treat each channel as one continuous byte stream
  and resync by searching for `SYNC`.
- **Decoder state.** Keep one decoder per channel. Follow the C ordering: take `step` from the
  table, compute the difference, then update the index.
- **Plus stereo (0x06).** The SYNC payload is 8 bytes (idxL, predL, idxR, predR) and the data
  bytes alternate L/R. This is inferred from the JavaScript decoder and is **unverified**.
  - Implement it behind the same interface and downmix to mono.
  - Treat a live check of this as a quickstart item.
- **Cost.** About 48 k samples/s for wide FM is roughly 5–10 % of one Pi 4 core in CPython,
  within the constitution's 25 % budget. If profiling disagrees, the decode loop is the single
  place to optimise (e.g. `array` and a precomputed table).

**Tests**: an ADPCM *encoder* ported into the test suite lets us round-trip synthetic tones, cut
frames at random boundaries, inject garbage before a SYNC, and test stereo interleaving. No
receiver needed (constitution V).

## R5. OpenWebRX+ bot ban and profile locking

**Finding**: On Plus, every profile change and every new connection from an IP adds
`10 - seconds since your last one` to a score. A score of 30 bans the IP for 720 minutes
(`owrx/client.py` robotScore; `bot_ban_enabled` defaults to true). All SimpleSdr traffic comes
from the Pi's (or Docker gateway's) IP.

**Decision**:
- A listening session reuses **one websocket connection**. Changing bookmarks within the same
  session retunes over that connection (dspcontrol), and switches profile there if needed,
  instead of reconnecting.
- When a stream ends, the session's websocket is kept for a **15 s grace period** so that a quick
  re-tap reuses it. After that it closes. Closing it lets the SDR stop when nobody else is
  listening (FR-013).
- Profile switches go through a rate limiter: at most one switch every 5 s. Faster taps wait in
  the "connecting" state.
- SimpleSdr never enumerates profiles over the websocket.
- **Profile locking**: profiles marked `key_locked` refuse switching unless the magic key is sent.
  `OWRX_MAGIC_KEY` is optional configuration. It stays on the server and is never sent to the
  browser.
- Upstream OpenWebRX does not check profile switches at all.

## R6. Delivering audio to the phone (background / lock-screen playback)

**Decision**:
- The server re-encodes the audio to **MP3** and serves it as an endless HTTP response
  (`audio/mpeg`, chunked). The browser plays it in a plain `<audio>` element.
- **Implementation update:** the image uses `lame` (`-r -s <rate> … --resample 44.1 --flush`)
  instead of ffmpeg, which cuts the image from 859 MB to 229 MB. ffmpeg remains a supported
  fallback.
- Encoding uses one encoder subprocess per active stream. The original ffmpeg design was:
  `-f s16le -ar <12000|48000> -ac 1 -i pipe:0 -ar 44100 -ac 1 -c:a libmp3lame -b:a ${AUDIO_BITRATE} -f mp3 pipe:1`.
- The **Media Session API** puts the bookmark name and play/pause on the lock screen.
- Pause/Stop ends the stream and calls `DELETE api/sessions/{id}`. Play starts a fresh stream, so
  the listener never hears stale buffered audio.

**Rationale**:
- iOS Safari and Android Chrome keep `<audio>` media playing when the screen is locked or in the
  background, but suspend Web Audio API graphs. The browser-side ADPCM decoding that OpenWebRX
  itself uses cannot meet FR-016.
- Progressive MP3 is the most widely supported live format, the same one web radio uses.
- Output is resampled to 44.1 kHz because some browsers handle MP3 at 12 kHz (MPEG-2.5) poorly.
- ffmpeg is cheap on a Pi at these rates.

**Alternatives rejected**:
- HLS: needs segmenting, adds 6–20 s latency, and has more moving parts.
- Opus/WebM: weaker iOS support for live progressive streams.
- WAV/PCM stream: 700 kbps, and iOS handles endless WAV poorly.
- The `lameenc` Python package: armv7 wheel availability is uncertain, and ffmpeg is in Debian.

## R7. Service technology

**Decision**:
- **Language**: Python 3.12.
- **Dependency**: **aiohttp**, the only runtime dependency. It is one library for both the HTTP
  server (including streamed responses) and the websocket client, and asyncio handles a few
  concurrent streams easily.
- **Frontend**: vanilla HTML/CSS/JS served as static files, with no build step.
- **Tests**: pytest + pytest-aiohttp. A **fake OpenWebRX websocket server** fixture (aiohttp)
  replays handshake, config, profile switches and ADPCM audio for integration tests.

**Alternatives rejected**:
- FastAPI + websockets: two libraries where one will do.
- Node.js: also fine, but the user input asked for Python.
- A SPA framework: overkill for one list and one player (constitution I).

## R8. Container image, Portainer stack

**Decision**:
- **Base image**: `python:3.12-slim-bookworm` with Debian `ffmpeg`, running as a non-root user
  `simplesdr`.
- **Multi-arch build**: built for `linux/arm64`, `linux/arm/v7` and `linux/amd64` with
  `docker buildx` in a GitHub Actions workflow, published to GHCR.
- **Compose file**: `docker-compose.yml` uses `image: ${SIMPLESDR_IMAGE:-ghcr.io/OWNER/simplesdr:latest}`.
  `OWNER` is filled in when the repository is created.
- **Two ways to deploy in Portainer**:
  - *Web editor*: paste the compose file and set env vars in the stack UI.
  - *Repository*: point the stack at the Git repo. Portainer supports `build:` for Git stacks; an
    alternative `docker-compose.build.yml` builds on the Pi for people who don't use GHCR.
- **Settings**: every setting is an env var with a default, defined in `stack.env.example`. Mounts
  are configurable, e.g. `OWRX_DATA_HOST_PATH` (default `/var/lib/openwebrx`), mounted `:ro`.
  - If OpenWebRX itself runs in Docker with a named volume, the compose file documents how to
    point at that volume instead (`external: true`).
- **Reaching an OpenWebRX on the same Pi**: `OWRX_URL` defaults to
  `http://host.docker.internal:8073`, with `extra_hosts: host.docker.internal:host-gateway`.
- **Health check**: `GET healthz`.

## R9. Caddy reverse proxy (Caddy installed on the host)

**Decision**:
- **Port**: the container publishes `${SIMPLESDR_BIND:-0.0.0.0}:${SIMPLESDR_PORT:-8080}`. Set the
  bind address to `127.0.0.1` to force all access through Caddy.
- **Example Caddyfile** in `deploy/caddy/Caddyfile.example`, three variants:
  1. **Own hostname**:
     `radio.example.com { reverse_proxy 127.0.0.1:8080 { flush_interval -1 } }`
  2. **Path prefix**: `handle_path /radio/* { reverse_proxy … }`, plus a `redir /radio /radio/`.
     The app needs no prefix setting because every URL is relative (contract).
  3. **Optional `basic_auth`** with a `caddy hash-password` hash.
- **`flush_interval -1`** makes Caddy flush streamed audio immediately instead of buffering it.
- **TLS**: Caddy obtains HTTPS automatically.

**Notes**:
- Basic auth works with `<audio>` on the same origin, because the browser reuses the page's
  credentials.
- iOS home-screen web apps sometimes lose basic-auth prompts. The quickstart notes this and
  recommends Cloudflare Access or VPN access as alternatives.

## R10. Cloudflare Tunnel

**Decision**: `deploy/cloudflared/docker-compose.cloudflared.yml` is an optional second Portainer
stack running `cloudflare/cloudflared tunnel run`.
- The tunnel is token-based (`TUNNEL_TOKEN` env var), and its public hostname points to
  `http://host.docker.internal:8080`. Pointing it at Caddy instead also works.
- Protection is a **Cloudflare Access** application (one-time PIN or identity provider) on that
  hostname. This uses a cookie on the same origin, so `<audio>` requests are authorised.
- **Streaming**: the audio stream sends bytes continuously, so Cloudflare's idle and
  first-byte timeouts don't apply. `Cache-Control: no-store` stops edge caching.

**Note**: Cloudflare's terms restrict serving large amounts of non-HTML media on non-media plans.
One personal listener at about 96 kbps is small, but the quickstart mentions this so the user can
judge. Caddy (or a VPN) avoids the question entirely.
