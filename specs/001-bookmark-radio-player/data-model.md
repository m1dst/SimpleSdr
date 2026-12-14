# Data Model: Bookmark Radio Player

SimpleSdr has no database. All entities are in memory, derived from OpenWebRX's files (read-only) and
its websocket. See [research.md](./research.md) R1, R2 and R5 for the sources.

## Profile (band)

One OpenWebRX SDR profile; defines which frequencies can be played without retuning the SDR.

| Field | Type | Source / rule |
|---|---|---|
| `id` | str | `"<sdr_id>\|<profile_id>"`, matching OpenWebRX's `selectprofile` format |
| `name` | str | `"<sdr name> <profile name>"` |
| `center_freq` | int Hz | settings.json, or status.json in the fallback |
| `samp_rate` | int Hz | settings.json `samp_rate`, or status.json `sample_rate` |
| `low` / `high` | int Hz | `center_freq ∓ samp_rate/2`, each shrunk by 2 % of `samp_rate` |

Rule: `covers(f) = low <= f <= high`.

## Bookmark

| Field | Type | Rule |
|---|---|---|
| `id` | str | first 12 hex chars of sha1(`name\|frequency\|modulation`); stable across reloads |
| `name` | str | required, non-empty after trim; otherwise skipped with a log warning |
| `frequency` | int Hz | required, > 0; otherwise skipped |
| `modulation` | str | lower-cased; required |
| `profile_id` | str \| null | chosen covering profile: current profile first, otherwise the one whose centre is closest |
| `playable` | bool | `profile_id != null` and the mode is in the playable set (research R3) |
| `unplayable_reason` | enum \| null | `not_covered` \| `unsupported_mode` |

**Duplicates.** Entries with the same `(name, frequency, modulation)` are collapsed. The Plus
merge order decides which wins: later files override earlier ones.

**Sort order.** Within a band, sort by frequency. Bands are ordered with the current profile
first, then by name.

## Receiver state (singleton)

| Field | Type | Notes |
|---|---|---|
| `reachable` | bool | last result of probing `GET {OWRX_URL}/status.json` (cached for 10 s) or of a live websocket |
| `current_profile` | str \| null | last `profile_id` seen on any session's websocket, or the first profile of status.json |
| `message` | str \| null | human-readable problem description, for example "Receiver offline", or "bookmarks limited to current band (data dir not mounted)" |

## Listening session

One per browser tab (the client generates the `session` id).

| Field | Type | Notes |
|---|---|---|
| `id` | str | `[A-Za-z0-9_-]{8,64}` |
| `bookmark_id` | str | currently selected bookmark |
| `state` | enum | see the state machine below |
| `message` | str \| null | reason for `error` |
| `owrx` | websocket connection | reused across bookmarks; 15 s grace after a stream ends (R5) |
| `encoder` | ffmpeg process | one per active stream |
| `last_activity` | timestamp | for grace and cleanup |

### State machine

```text
            GET stream/{id}
 stopped ───────────────────▶ connecting ──first audio bytes──▶ playing
    ▲                          │   │                              │
    │         DELETE / client  │   │ timeout (10 s), backoff,     │ receiver lost, profile changed
    │         disconnect       │   │ selectprofile refused        │ by someone else and bookmark
    ├──────────────────────────┘   ▼                              │ no longer covered,
    │                            error ◀──────────────────────────┘ no audio for 10 s
    │                              │
    └──────── DELETE / new GET ────┘
```

- **New stream on a playing session.** A `GET stream/...` for a session that is already playing
  first ends the previous stream (FR-004). The session then goes straight to `connecting` and
  keeps its websocket.
- **Leaving `playing` or `connecting`.** The encoder is killed immediately. The websocket is
  closed after the 15 s grace period, unless a new stream claims it.
- **Profile changed by someone else.** If the bookmark is still covered, retune with
  `offset_freq = frequency - new center_freq` and carry on. If it is not covered, go to `error`
  with the message "Receiver was switched to another band".

## Configuration

See the environment variable table in [contracts/http-api.md](./contracts/http-api.md).
Configuration is validated at startup. A bad value (for example an `OWRX_URL` that is not a URL)
exits with a clear log line. A missing data dir only produces a warning and turns on the fallback.
