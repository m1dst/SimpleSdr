# Implementation Plan: Bookmark Radio Player

**Branch**: `001-bookmark-radio-player` | **Date**: 2026-12-14 | **Spec**: [spec.md](./spec.md)

## Summary

SimpleSdr is a small Python (aiohttp) service in one multi-arch Docker image.

- **Bookmark list.** It reads OpenWebRX's bookmark and profile definitions from its data dir,
  mounted read-only. It serves a mobile-first page listing every bookmark, grouped by band.
- **Playback.** When a bookmark is tapped, the service connects to OpenWebRX's websocket the way
  the browser client does. It switches profile if needed, tunes, and decodes the ADPCM audio. It
  re-encodes the audio to MP3 with ffmpeg and serves it as an endless HTTP stream.
- **Lock-screen playback.** The phone plays the stream in a plain `<audio>` element with Media
  Session metadata, so playback continues when the screen is locked.
- **Deployment.** The project ships a compose file that also works as a Portainer stack, Caddy
  examples (own hostname or path prefix, with optional basic auth), and a Cloudflare Tunnel stack.

## Technical Context

**Language/Version**: Python 3.12; HTML5/CSS/vanilla ES2020 for the page

**Primary Dependencies**: aiohttp (HTTP server + websocket client); `lame` MP3 encoder (Debian
package, run as a subprocess; `ffmpeg` accepted as a fallback for development). No frontend framework.

**Storage**: None. OpenWebRX files are read-only inputs; all state is in memory.

**Testing**: pytest, pytest-aiohttp; a fake OpenWebRX websocket server fixture; a test-only ADPCM
encoder for round-trip fixtures

**Target Platform**: Linux containers on linux/arm64, linux/arm/v7 (Raspberry Pi) and
linux/amd64. Browsers: iOS Safari 16+, Android Chrome, current desktop browsers.

**Project Type**: Web service with a static single-page frontend

**Performance Goals**: Audio starts in ≤5 s within the current band and ≤8 s with a band switch.
Up to 3 concurrent streams.

**Constraints**: <25 % of one Pi 4 core and <150 MB RAM per stream. Zero OpenWebRX connections
when idle (after the 15 s grace period). Every URL is relative, so the app works under a proxy
path prefix. Streams are unbuffered through Caddy and Cloudflare.

**Scale/Scope**: 1–3 listeners, at most a few hundred bookmarks, one page

## Constitution Check

*GATE: checked before Phase 0, and re-checked after Phase 1 against constitution v1.1.0.*

| Principle | Status | Evidence |
|---|---|---|
| I. Simplicity First | PASS | One image, one runtime Python dependency (aiohttp) plus ffmpeg. No waterfall, decoders, accounts or recording. The ffmpeg dependency is justified below. |
| II. Mobile-First Listening | PASS | Single-column list, 48 px rows. Playback only starts from a tap. `<audio>` + Media Session for iOS and Android (research R6). |
| III. Pi-Friendly Footprint | PASS | arm64, armv7 and amd64 builds. Budget measured in quickstart F. Receiver connection closed after grace (FR-013). |
| IV. OpenWebRX Is the Source | PASS (note) | Uses the browser client's websocket protocol and read-only files. No patches. `OWRX_URL` comes from env. The note: reading settings.json and bookmarks.json directly uses OpenWebRX's storage format rather than a network API. Nothing else exposes all bookmarks (R1), and there is a status.json fallback. |
| V. Verifiable Behaviour | PASS | ADPCM, bookmark and profile parsing, and the session state machine are tested with synthetic fixtures and a fake server. Quickstart C1–C11 are the manual checks. Every failure maps to a visible message. |
| Deployment constraints | PASS | One compose file for both Portainer modes, env-only config, non-root user, one port, relative URLs, Caddy and Cloudflare examples, auth delegated to the proxy. |

Post-design re-check: **PASS**. No new violations came out of the Phase 1 artifacts.

## Project Structure

### Documentation (this feature)

```text
specs/001-bookmark-radio-player/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── http-api.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/simplesdr/
├── __main__.py          # entry point: config → app → run
├── config.py            # env parsing & validation
├── app.py               # aiohttp app factory, routes (contract), static files
├── catalog.py           # bookmarks.json / bookmarks.d / settings.json loading, coverage, mtime reload
├── status_probe.py      # status.json fallback + reachability cache
├── owrx_client.py       # websocket protocol: handshake, config merge, selectprofile, dspcontrol, frames
├── adpcm.py             # IMA ADPCM + SYNC framing decoder (mono & Plus stereo→mono)
├── modes.py             # playable modes, filter defaults, HD/stereo channel mapping
├── encoder.py           # ffmpeg subprocess wrapper (PCM in → MP3 chunks out)
├── sessions.py          # listening sessions, state machine, grace period, profile-switch limiter
└── static/
    ├── index.html
    ├── app.css
    ├── app.js           # list, player, Media Session, relative URLs
    ├── manifest.webmanifest
    └── icon.svg

tests/
├── conftest.py          # fake OpenWebRX server, test ADPCM encoder, sample data dirs
├── unit/                # adpcm, catalog, modes, config, sessions
└── integration/         # HTTP contract end-to-end against the fake receiver

deploy/
├── caddy/Caddyfile.example
└── cloudflared/docker-compose.cloudflared.yml

Dockerfile
docker-compose.yml           # Portainer-ready (image from GHCR)
docker-compose.build.yml     # optional: build on the Pi from Git
stack.env.example
.github/workflows/image.yml  # buildx multi-arch → GHCR
pyproject.toml
README.md
```

**Structure Decision**: A single project. The frontend is a handful of static files served by the
same aiohttp app, so there is no separate frontend project and no build step.

## Complexity Tracking

| Addition | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| MP3 encoder (`lame`) in the image | The phone needs a lock-screen-capable stream (FR-016), which means an MP3 stream that `<audio>` can play | Browser-side decoding through Web Audio is suspended when the screen locks. Pure-Python MP3 encoding has no reliable armv7 wheels. |
| Server-side ADPCM decoding | OpenWebRX audio compression is set by the server, and the default is ADPCM | Asking users to set `audio_compression: none` would need changes to OpenWebRX (constitution IV) and also affects their other clients. |
| Session websocket reuse and switch rate limiter | OpenWebRX+ bans an IP after rapid reconnects or profile changes (research R5) | Connecting fresh per tap risks a 12-hour ban of the Pi's IP. |

## Risks

- **OpenWebRX+ stereo ADPCM layout is unverified.** It is inferred from the JavaScript decoder.
  Quickstart C11 checks it, and it is isolated in `adpcm.py`.
- **status.json-to-profile-id matching is inferred.** It is only used when the data dir isn't
  mounted.
- **Cloudflare terms for media.** This is documented, and Caddy is the primary remote path.

## Implementation Notes (deviations from the plan)

- **Audio channel choice.** The audio channel (0x02, 0x04 or 0x06) and its sample rate are taken
  from the frames that actually arrive, not predicted from the mode. This is more robust across
  upstream and OpenWebRX+, so `modes.py` keeps no HD-mode table.
- **Encoder: `lame` instead of ffmpeg.** Debian's ffmpeg made the image 859 MB, almost all of it
  video and X11 libraries we never use. `lame` reads raw PCM, resamples and encodes MP3 in under
  1 MB, and the image is now 229 MB. The encoder wrapper still accepts ffmpeg (auto-detected) for
  development machines. The full suite passes with both.
- **Handler cancellation.** aiohttp can cancel the request handler right after a client
  disconnects. `SessionManager.finish` now does its state bookkeeping before awaiting anything,
  found by running the suite on Linux.
- **ffmpeg start-up (fallback encoder only).** ffmpeg runs with `-probesize 32 -analyzeduration 0 -fflags +nobuffer`.
  Without these it buffered about 4 s of narrowband audio before emitting MP3. First audio now
  reaches the browser in about 0.2 s, measured in tests.
- **OpenWebRX+ `bookmarks.d` mount.** It is commented out by default in the compose files. A short
  bind-mount syntax would otherwise create an empty `/etc/openwebrx` on hosts without OpenWebRX+.
- **Building the Pi image.** The Dockerfile uses a wheel-building stage, so armv7 builds work even
  where aiohttp has no prebuilt wheels.
- **Pinned stations (US5).**
  - Each station has its own manifest: `id` and `start_url` are `./?play=<id>`, so every pinned
    station is a separate home-screen app.
  - The server renders the station name into `<title>`, the Apple title and the manifest link.
  - While the pin sheet is open, the client swaps the URL and manifest to the station.
  - Audio auto-starts on open. If the browser blocks it (`NotAllowedError`, always on iOS), a
    full-screen tap-to-listen button appears (constitution v1.2.0, principle II).
  - Checked in mobile-emulated Edge with sound both blocked and allowed.
- **Stream shutdown tracking.** The session manager tracks every stream until its encoder has
  exited, so shutdown never leaves an orphaned encoder process.
- **Superseded requests.** A stream request replaced by a newer one for the same session returns
  **409 `superseded`**. This is an addition to the contract's error list.
- **Admin-login bookmark source (FR-024, added after release).** `admin_source.py` logs into
  OpenWebRX with `OWRX_ADMIN_USER`/`OWRX_ADMIN_PASSWORD` and parses `/settings/bookmarks` when the
  data dir is missing (research R1, second fallback). The page is cached for 5 s and the session
  is reused; a failed login is retried after 30 s and shown in the banner. The secrets are
  excluded from `Config`'s repr.
