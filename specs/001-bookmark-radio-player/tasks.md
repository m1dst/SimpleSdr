---
description: "Task list for Bookmark Radio Player"
---

# Tasks: Bookmark Radio Player

**Input**: Design documents from `specs/001-bookmark-radio-player/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/http-api.md, quickstart.md

**Tests**: Included. Constitution principle V requires automated tests, without a live receiver,
for every part that parses or translates OpenWebRX data: bookmarks, profiles and audio framing.

**Organization**: Tasks are grouped by user story. Deployment (FR-018 to FR-021) has its own phase
after the stories.

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

- [X] T001 Create the folder layout from plan.md, with empty `__init__.py` in `src/simplesdr/`, `tests/unit/` and `tests/integration/`
- [X] T002 Create `pyproject.toml`: package `simplesdr`, Python >=3.12, dependency `aiohttp>=3.9`, extra `test` = pytest, pytest-aiohttp, pytest-asyncio; pytest config `asyncio_mode=auto`, `testpaths=tests`, `pythonpath=src`
- [X] T003 [P] Create `.gitignore` and `.dockerignore` (venv, caches, `.specify`, `specs`, `.claude`, tests from the image)

---

## Phase 2: Foundational (blocks all stories)

- [X] T004 [P] Implement `Config` in `src/simplesdr/config.py`: parse every env var in contracts/http-api.md (Configuration contract), with defaults. Validate `OWRX_URL` scheme/host, `PORT` range, `AUDIO_BITRATE` pattern and `GRACE_SECONDS` >= 0. Raise `ConfigError` on bad values. Derive `ws_url` (http→ws, https→wss, + `/ws/`) and `status_url`.
- [X] T005 [P] Implement `src/simplesdr/modes.py`: playable mode set, unsupported data modes, filter defaults table (research R3), `is_hd(mode)` for the 0x04 channel (wfm, dab) and the stereo modes for 0x06 (bcfm, drm, hdr, dab on Plus). Unknown modes count as playable with ±4000 Hz filters.
- [X] T006 [P] Implement the IMA ADPCM SYNC-framed decoder in `src/simplesdr/adpcm.py`: class `SyncAdpcmDecoder(stereo=False)`; `feed(bytes) -> array('h')` of mono samples. Handles SYNC blocks split across feeds, resyncs on garbage, and downmixes stereo. Follow research R4 and C ordering.
- [X] T007 [P] Test-only ADPCM encoder plus a fake OpenWebRX websocket server in `tests/conftest.py`. The server does the handshake reply, sends a config with `profile_id`, center/samp rate and `audio_compression`, sends a profiles message, handles selectprofile (sends a new config), dspcontrol and backoff, then streams a sine tone as 0x02/0x04 ADPCM frames once started. Also add sample data dir fixtures (bookmarks.json, settings.json, bookmarks.d).
- [X] T008 [P] Unit tests for the decoder in `tests/unit/test_adpcm.py`: round-trip a tone (error < 2 %), splits at random boundaries, garbage before SYNC, stereo downmix, plain int16 passthrough helper.
- [X] T009 [P] Unit tests for config and modes in `tests/unit/test_config_modes.py`
- [X] T010 Set up logging (stdout, `LOG_LEVEL`) and the entry point in `src/simplesdr/__main__.py`, which builds the app via `create_app(config)` from `src/simplesdr/app.py` (an app skeleton plus a `healthz` route at this stage).

**Checkpoint**: `pytest` passes for adpcm, config and modes.

---

## Phase 3: User Story 1 — Tap a bookmark and listen (P1) 🎯 MVP

**Goal**: A list of all bookmarks grouped by band; tapping one plays its audio, switching band if
needed.

**Independent Test**: quickstart C1–C4; in CI, integration tests against the fake receiver.

### Tests for US1

- [X] T011 [P] [US1] Catalog unit tests in `tests/unit/test_catalog.py`: bookmark validation and dedup, stable ids (data-model.md Bookmark.id, Bookmark.name, Bookmark.frequency, Bookmark.modulation), profile coverage with the 2 % margin (data-model.md Profile.low / Profile.high), preferred profile choice (Bookmark.profile_id), `unplayable_reason` values (Bookmark.playable, Bookmark.unplayable_reason), Plus `bookmarks.d` merge order, mtime reload, fallback when no data dir.
- [X] T012 [P] [US1] Contract tests for `api/bookmarks` and `stream/{id}` in `tests/integration/test_http_contract.py`: JSON shape; 404 for an unknown bookmark, 409 for an unplayable one, 503 on backoff or unreachable; stream returns `audio/mpeg` and the required headers, with MP3 frames in the body; a profile switch is sent for an out-of-band bookmark; a second stream with the same session ends the first.

### Implementation for US1

- [X] T013 [P] [US1] Implement `src/simplesdr/catalog.py`:
  - Dataclasses `Profile` and `Bookmark` (data-model.md Profile.*, Bookmark.*).
  - `Catalog` loads `settings.json` (only the `sdrs` subtree) and the bookmark files following research R1 and R2, and reloads when a file's mtime changes.
  - `catalog.view(current_profile)` returns bands plus unassigned bookmarks, with the sort order from data-model.md.
- [X] T014 [P] [US1] Implement `src/simplesdr/status_probe.py`:
  - `ReceiverState` (data-model.md Receiver state: reachable, current_profile, message).
  - A 10 s cached `GET status.json` probe.
  - A fallback that builds `Profile`s from status.json together with a websocket `profiles` list, matched by name and order (research R2).
- [X] T015 [P] [US1] Implement `src/simplesdr/owrx_client.py`, class `OwrxConnection`:
  - `connect()`: handshake, then connectionproperties; raise `ReceiverBusy` on backoff.
  - Config merge; it records `profiles` and `bookmarks` messages.
  - `select_profile(id, key)`: waits up to 10 s for the new config, otherwise `ProfileSwitchFailed`.
  - `tune(bookmark)`: sends dspcontrol params with allowed keys only, then `start`.
  - An async iterator of decoded PCM chunks: picks the channel by mode, decodes with `SyncAdpcmDecoder` or raw int16, and ignores FFT frames.
  - A callback when `profile_id` changes for an outside reason.
- [X] T016 [P] [US1] Implement `src/simplesdr/encoder.py`, class `Mp3Encoder`: runs ffmpeg as an asyncio subprocess with the args from research R6; `write(pcm)`; an async iterator of MP3 chunks; `close()` kills it within 2 s. The ffmpeg path can be configured for tests.
- [X] T017 [US1] Implement `src/simplesdr/sessions.py`, class `SessionManager` (data-model.md Listening session; the full state machine):
  - `start_stream(session_id, bookmark)`: reuses the session's `OwrxConnection` or opens one; switches profile through a rate limiter (one switch every 5 s); tunes; pumps PCM → encoder → yields MP3 chunks.
  - Ends a session's previous stream when a new one starts (FR-004).
  - Grace-period close (`GRACE_SECONDS`) and a cleanup task.
  - Handles an outside profile change: retune if the bookmark is still covered, otherwise error "Receiver was switched to another band".
  - Errors with no audio for 10 s.
  - Validates the session id format (data-model.md Listening session.id).
- [X] T018 [US1] Implement the routes in `src/simplesdr/app.py` following contracts/http-api.md:
  - `GET ./` and static files; `GET api/bookmarks`; `GET stream/{bookmark_id}` (a StreamResponse with the headers, cleaned up on client disconnect).
  - `GET`/`DELETE api/sessions/{session}`; `GET healthz`.
  - JSON error bodies.
  - The receiver's `current_profile` is updated from the live connections.
- [X] T019 [P] [US1] Create the page in `src/simplesdr/static/index.html`, `app.css`, `app.js`, `manifest.webmanifest`, `icon.svg`:
  - Mobile-first single column, rows at least 48 px high, bands as section headers.
  - Each row shows name, frequency (formatted MHz/kHz) and a mode badge; unplayable rows are greyed with their reason.
  - Tapping a row sets `<audio>.src` to the relative URL `stream/{id}?session=…` and plays it.
  - Connecting/playing/error state shown on the row.
  - Offline banner; retries `api/bookmarks` every 10 s while the receiver is unreachable (FR-008).
  - All URLs relative.

**Checkpoint**: US1 works end to end against the fake receiver; C1–C4 can be checked on a phone.

---

## Phase 4: User Story 2 — Stop and control playback (P2)

**Goal**: Stop button, volume, clear connecting/playing/stopped/error state.

**Independent Test**: quickstart C5; integration test for DELETE.

- [X] T020 [P] [US2] Integration tests in `tests/integration/test_sessions_api.py`: `DELETE api/sessions/{id}` ends the stream and returns 204 (idempotent); `GET api/sessions/{id}` reports connecting → playing → stopped; error state with its message after the fake receiver drops; websocket closed after the grace period.
- [X] T021 [US2] Add a player bar to `src/simplesdr/static/index.html`, `app.css` and `app.js`:
  - It shows the now-playing name and state, a Stop button (pauses audio, clears src, sends `DELETE api/sessions/{id}`), and a volume slider with its value saved to localStorage.
  - On audio `error`/`ended`, it fetches `api/sessions/{id}` and shows the message.
  - Note: iOS ignores `audio.volume`, so the slider is hidden there in favour of the hardware buttons.

**Checkpoint**: US1 + US2 work.

---

## Phase 5: User Story 3 — Listen with the screen locked (P3)

**Goal**: Background and lock-screen playback with media controls (FR-016).

**Independent Test**: quickstart C6–C7 on iOS and Android.

- [X] T022 [US3] Add Media Session support to `src/simplesdr/static/app.js`:
  - Metadata: title = bookmark name, artist = "SimpleSdr · <freq>", artwork = icon.
  - Action handlers: `play` restarts a fresh stream for the last bookmark; `pause` and `stop` do the same as Stop.
  - `playbackState` kept in sync.
  - When the page returns from the background (`visibilitychange`), resync the UI from `api/sessions/{id}`.
- [X] T023 [US3] Make the server keep streams alive in the background in `src/simplesdr/app.py`: no idle timeouts on the stream response, and the transport stays open while MP3 chunks flow. Add a regression test in `tests/integration/test_http_contract.py` that streams for at least 20 s of audio time.

**Checkpoint**: All stories work.

---

## Phase 6: Deployment — Docker, Portainer, Caddy, Cloudflare (FR-011, FR-018 to FR-021)

- [X] T024 [P] Write `Dockerfile`:
  - `python:3.12-slim-bookworm`, apt `ffmpeg`, pip install the package, non-root user `simplesdr`.
  - `EXPOSE 8080`, `HEALTHCHECK` on healthz, `CMD python -m simplesdr`.
- [X] T025 [P] Write `docker-compose.yml` so it works as a Portainer stack:
  - Image from `${SIMPLESDR_IMAGE}`.
  - Ports `${SIMPLESDR_BIND:-0.0.0.0}:${SIMPLESDR_PORT:-8080}:8080`.
  - `extra_hosts host.docker.internal:host-gateway`.
  - Read-only binds `${OWRX_DATA_HOST_PATH:-/var/lib/openwebrx}:/owrx/data:ro` and `${OWRX_ETC_HOST_PATH:-/etc/openwebrx}:/owrx/etc:ro`.
  - All env vars passed through; `restart: unless-stopped`.
  - Write `docker-compose.build.yml` (builds from Git context) and `stack.env.example`.
- [X] T026 [P] Write `deploy/caddy/Caddyfile.example`: own-hostname variant, `/radio/` path-prefix variant with `handle_path` + redir, an optional `basic_auth` block, and `flush_interval -1` in both variants.
- [X] T027 [P] Write `deploy/cloudflared/docker-compose.cloudflared.yml` (token-based tunnel, `extra_hosts` host-gateway, restart policy) and `deploy/cloudflared/README.md` (tunnel setup, public hostname, Access policy, the terms note).
- [X] T028 [P] Write `.github/workflows/image.yml`: run tests, then buildx + QEMU builds for linux/amd64, linux/arm64 and linux/arm/v7, pushed to `ghcr.io/${{ github.repository_owner }}/simplesdr` on main and tags.

---

## Phase 6b: User Story 4 — Find a bookmark quickly (P4, FR-022)

**Goal**: A search box that narrows the list while typing.

**Independent Test**: quickstart C12.

- [X] T033 [P] [US4] Write the pure matching helpers in `src/simplesdr/static/search.js` (`normalize`, `tokens`, `matches(haystack, query)`): lower-case, accent-folded, every word must match. Loadable in the browser and in Node.
- [X] T034 [US4] Add the search box to the header in `src/simplesdr/static/index.html` and `app.css`. It is sticky, 16 px text (so iOS doesn't zoom), and uses `type="search"` with no autocorrect.
- [X] T035 [US4] Filter the rows in `src/simplesdr/static/app.js`: build a search text per row (name, formatted frequency, mode label, band). Hide rows and bands that don't match. Show a "no matches" message with a clear button. Re-apply the search after every list reload. Enter closes the keyboard.
- [X] T036 [US4] Verify the helpers with Node, and add check C12 to `quickstart.md`. Done: the Node cases pass, and the real 297-bookmark list was rendered headless at 360 px with `?q=` searches.

---

## Phase 6c: User Story 5 — One-tap station on the home screen (P5, FR-023)

**Goal**: A pinned home-screen icon per station that opens and plays it.

**Independent Test**: quickstart C13–C14.

- [X] T037 [US5] Tests in `tests/integration/test_pinning.py`:
  - generic and per-bookmark `manifest.webmanifest` (name, start_url, id, content type);
  - `GET /?play=` renders the station name into `<title>` and the manifest link, HTML-escaped;
  - an unknown id serves the generic page.
- [X] T038 [US5] Server in `src/simplesdr/app.py`:
  - render `index.html` with the bookmark's title, Apple title and manifest link when `play` names a known bookmark;
  - add a dynamic `GET manifest.webmanifest` route;
  - remove `static/manifest.webmanifest` and point `index.html` at the relative `manifest.webmanifest`.
- [X] T039 [US5] Client in `src/simplesdr/static/index.html`, `app.css` and `app.js`:
  - read `?play=` and auto-start once the list loads and the receiver is reachable;
  - if the receiver is offline, wait and retry with the list refresh;
  - report a missing or unplayable pinned station in the banner;
  - when the browser refuses with `NotAllowedError`, show a full-screen "Tap to listen to <name>" button (never a silent "playing").
- [X] T040 [US5] Pin flow in `src/simplesdr/static/app.js` and `index.html`:
  - a pin button in the player bar (hidden when already running from the home screen);
  - it opens a sheet with iOS/Android instructions and the link;
  - while the sheet is open, the URL is `?play=<id>` (replaceState) and the manifest link, title and Apple title point at the station; Done restores them.
- [X] T041 [US5] Add checks C13 and C14 to `quickstart.md`, update the contract (done in the design step) and the README.

---

## Phase 6d: All bookmarks via the OpenWebRX admin login (FR-024, added after release)

- [X] T042 [P] Unit tests for the bookmark-editor parser (1.x and Plus layouts, escaping, empty page) and the admin config rules in `tests/unit/test_admin_source.py`.
- [X] T043 [P] Integration tests in `tests/integration/test_admin_login.py` against the fake receiver (now with `/login` and `/settings/bookmarks`): every band listed, playing a bookmark in another band, password never in any response, wrong password and Plus 403 fall back with a message, Plus layout, re-login after session expiry, data dir wins.
- [X] T044 `OWRX_ADMIN_USER`/`OWRX_ADMIN_PASSWORD` in `src/simplesdr/config.py` (both or neither, kept out of repr); `src/simplesdr/admin_source.py`; wire into `_catalog_data` and the banner in `src/simplesdr/app.py`.
- [X] T045 Document in README, `stack.env.example`, both compose files, the contract's env table, research R1 and plan notes.

---

## Phase 7: Polish & Cross-Cutting

- [X] T029 Write `README.md`: what it is, install with Docker or Portainer, OpenWebRX data dir mounting (host path versus a named volume), Caddy and Cloudflare sections linking to deploy/, configuration table, OpenWebRX+ bot-ban note, troubleshooting.
- [X] T030 Run the whole test suite and fix failures. Check that `pytest` needs no receiver.
- [X] T031 Run the quickstart A checks locally (docker build for the local arch, container health, `api/bookmarks` with the sample data dir).
- [X] T032 Mark the completed tasks in this file and note any deviation from the plan in plan.md.

---

## Dependencies & Execution Order

- Setup → Foundational → US1 → US2 → US3 → Deployment → Polish.
- **Within US1**: T013, T014, T015 and T016 can run in parallel (different files). T017 depends on T013–T016. T018 depends on T017. T019 can run in parallel with all of them because the UI depends only on the contract.
- **US2 and US3** extend `app.js`, so they run after T019. Their server parts are already in T017 and T018.
- **Deployment** depends only on Phase 2's entry point, so it can run in parallel with the stories.

### Parallel examples

- Phase 2: T004, T005, T006 and T007 together, then T008 and T009.
- US1: T013, T014, T015, T016 and T019 together, then T017, then T018. Tests T011 and T012 are written first.
- Deployment: T024–T028 all in parallel.

## Implementation Strategy

1. **MVP**: Phases 1–3 deliver tap-to-listen, checkable on the LAN.
2. **Add** US2 (stop/volume) and US3 (lock screen). These are small frontend increments.
3. **Package** for the Pi and proxies (Phase 6), then polish.
