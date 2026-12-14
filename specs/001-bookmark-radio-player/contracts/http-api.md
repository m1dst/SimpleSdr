# Contract: SimpleSdr HTTP interface

The browser talks only to SimpleSdr. All paths below are **relative** to the app's base URL, so the
app works at `https://radio.example.com/` and at `https://pi.example.com/radio/` alike
(constitution: reverse-proxy friendly). The frontend MUST build URLs relative to the document
(`api/bookmarks`, never `/api/bookmarks`).

No endpoint requires authentication; protection is the proxy's job (FR-021).

---

## `GET ./` (index)

Returns the single-page UI (`text/html`). Static assets live under `static/` and are referenced
relatively.

- **Query `play={bookmark_id}`** (optional, FR-023): the page starts that bookmark on load.
  - The server renders the page title and the `<link rel="manifest">` for that bookmark, so the
    home-screen shortcut is named after it and reopens this link.
  - If the id is unknown, the generic page is served, and the client reports the missing station.
- **Query `q=...`** (optional): pre-fills the search box (FR-022).

## `GET manifest.webmanifest`

Web app manifest (`application/manifest+json`, `Cache-Control: no-cache`).

- **Without parameters**: the generic app, with `start_url` `./`.
- **With `play={bookmark_id}`** of a known bookmark:
  - `name` and `short_name` are the bookmark name;
  - `start_url` is `./?play={id}`;
  - `id` is `./?play={id}`, so each pinned station is a separate home-screen app.

  An unknown id gives the generic manifest.

## `GET api/bookmarks`

Returns every OpenWebRX bookmark, grouped by band (profile), with playability resolved.

**200 OK** `application/json`

```json
{
  "receiver": {
    "reachable": true,
    "current_profile": "rtlsdr|fm",
    "message": null
  },
  "bands": [
    {
      "profile": "rtlsdr|fm",
      "name": "FM Broadcast",
      "center_freq": 98000000,
      "samp_rate": 2400000,
      "bookmarks": [
        {
          "id": "b3f1c2",
          "name": "Local FM",
          "frequency": 98400000,
          "modulation": "wfm",
          "playable": true,
          "unplayable_reason": null
        }
      ]
    }
  ],
  "unassigned": [
    {
      "id": "9a0e11",
      "name": "Shortwave Time Signal",
      "frequency": 10000000,
      "modulation": "am",
      "playable": false,
      "unplayable_reason": "not_covered"
    }
  ]
}
```

- `id`: stable for an unchanged bookmark (hash of name + frequency + modulation).
- `unplayable_reason`: `null` | `not_covered` (no profile covers the frequency) |
  `unsupported_mode` (digital/data mode with no audio).
- A bookmark covered by more than one profile is listed once, under the preferred profile
  (current profile first, then the profile whose centre is closest).
- If the receiver is unreachable, still **200** with `receiver.reachable=false`, a human-readable
  `receiver.message`, and whatever bookmarks could be read (may be empty).
- `Cache-Control: no-store` so bookmark edits show on reload (FR-014).

## `GET stream/{bookmark_id}` (audio)

Starts a listening session and returns a never-ending audio stream.

- Query: `session` (required, client-generated random id, 8–64 chars `[A-Za-z0-9_-]`).
- **200 OK**, `Content-Type: audio/mpeg`, `Cache-Control: no-cache, no-store`,
  `X-Accel-Buffering: no`, no `Content-Length` (chunked / streamed). Audio: MP3, mono,
  see research.md for rate/bitrate.
- Opening it may switch the receiver's profile (FR-015) before audio starts.
- A new stream request with the same `session` ends that session's previous stream first
  (FR-004).
- When the HTTP client disconnects, the server MUST close its OpenWebRX connection and encoder
  within 5 s (FR-013).
- Errors before audio starts: **400** missing/invalid session, **404** unknown bookmark,
  **409** bookmark not playable (or `superseded` by a newer request for the same session),
  **503** receiver unreachable or OpenWebRX refused the client (full). Body:
  `{"error": "<code>", "message": "<human text>"}`.
- Errors after audio started (receiver dropped, profile switched by someone else): the stream
  ends; the reason is available via `api/sessions/{session}`.

## `GET api/sessions/{session}`

Lets the UI explain why a stream ended or is still connecting.

**200 OK**

```json
{ "state": "connecting", "bookmark_id": "b3f1c2", "message": null }
```

`state`: `connecting` | `playing` | `stopped` | `error`. Unknown session → `{"state":"stopped"}`.

## `DELETE api/sessions/{session}`

Stops that session's stream server-side (used by the Stop button and lock-screen pause, in
addition to the browser dropping the connection). **204 No Content**, idempotent.

## `GET healthz`

**200** `{"status":"ok","receiver_reachable":true}` for Docker/Portainer health checks.
Never contacts the SDR's audio path; at most a cached reachability flag.

---

## Configuration contract (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `OWRX_URL` | `http://host.docker.internal:8073` | Base URL of the OpenWebRX receiver (no trailing path needed; a path prefix is allowed) |
| `OWRX_DATA_DIR` | `/owrx/data` | Container path of the read-only mount of OpenWebRX's data dir (`bookmarks.json`, `settings.json`); research R1/R2 |
| `OWRX_ETC_DIR` | `/owrx/etc` | Optional read-only mount of `/etc/openwebrx` (OpenWebRX+ `bookmarks.d`) |
| `OWRX_MAGIC_KEY` | *(empty)* | Optional OpenWebRX+ magic key for `key_locked` profiles; never sent to the browser |
| `OWRX_ADMIN_USER` / `OWRX_ADMIN_PASSWORD` | *(empty)* | Optional OpenWebRX admin login. Used only when the data dir is not mounted, to read every bookmark from OpenWebRX's bookmark editor (`/settings/bookmarks`). Set both or neither. Sent only to OpenWebRX; never logged or sent to the browser |
| `GRACE_SECONDS` | `15` | Keep a session's receiver connection open this long after its stream ends (research R5) |
| `PORT` | `8080` | HTTP listen port inside the container |
| `AUDIO_BITRATE` | `96k` | MP3 bitrate (`64k`…`128k`) |
| `LOG_LEVEL` | `INFO` | Python log level |
| `ENCODER_PATH` | *(auto: `lame`, then `ffmpeg`)* | MP3 encoder binary |
