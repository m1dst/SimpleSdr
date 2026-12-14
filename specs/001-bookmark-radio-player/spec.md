# Feature Specification: Bookmark Radio Player

**Feature Branch**: `001-bookmark-radio-player`

**Created**: 2026-12-14

**Status**: Draft

**Input**: User description: "I want a simple web app I can run on a raspberry pi via docker that
connects to my openwebrx sdr and presents me a simple list of bookmarks. When a bookmark is clicked,
the stream is played in the browser. It should work on a mobile phone."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Tap a bookmark and listen (Priority: P1)

The listener opens SimpleSdr on their phone. They see a list of their radio bookmarks
(for example "Local FM 98.4", "Airband Tower 118.1"), each showing its name and frequency.
They tap one and, within a few seconds, hear that station through the phone's speaker or
headphones. The selected bookmark is highlighted and shows that it is playing.

**Why this priority**: This is the whole product. Without it there is nothing to use.

**Independent Test**: With a reachable OpenWebRX receiver that has at least one bookmark, open the
page on a phone, tap the bookmark, and confirm the station's audio is heard.

**Acceptance Scenarios**:

1. **Given** the receiver is online and has bookmarks, **When** the listener opens the page,
   **Then** the bookmarks are listed with name, frequency and mode.
2. **Given** the bookmark list is shown, **When** the listener taps a bookmark,
   **Then** audio for that bookmark starts within 5 seconds and the bookmark is marked as playing.
3. **Given** a bookmark is playing, **When** the listener taps a different bookmark,
   **Then** the first stops and the second starts, with no overlap of the two.

---

### User Story 2 - Stop and control playback (Priority: P2)

While listening, the listener can stop playback with one tap and adjust volume. They can always
see which bookmark is playing and whether the stream is connecting, playing or has failed.

**Why this priority**: Listening without a clear way to stop, or without knowing the state,
is frustrating, but story 1 alone already delivers value.

**Independent Test**: Start a bookmark, then use the stop control and the volume control, and
check that the state indicator matches what is heard.

**Acceptance Scenarios**:

1. **Given** a bookmark is playing, **When** the listener taps Stop, **Then** audio stops within
   1 second and no bookmark is shown as playing.
2. **Given** a bookmark is playing, **When** the listener changes the volume, **Then** the
   loudness changes accordingly.
3. **Given** the listener tapped a bookmark, **When** the stream is still being set up,
   **Then** the bookmark shows a "connecting" state until audio begins.

---

### User Story 3 - Listen with the screen locked (Priority: P3)

The listener starts a station, locks the phone or switches to another app, and keeps hearing the
station, like a normal internet radio app.

**Why this priority**: Makes it practical for longer listening, but the core flow works without it.

**Independent Test**: Start a bookmark on a phone, lock the screen, and confirm audio continues
for at least 5 minutes.

**Acceptance Scenarios**:

1. **Given** a bookmark is playing, **When** the phone screen is locked,
   **Then** audio keeps playing.
2. **Given** a bookmark is playing and the listener switches to another app, **When** they return
   to the browser, **Then** audio has continued and the page still shows the bookmark as playing.
3. **Given** a bookmark is playing with the screen locked, **When** the phone's lock-screen media
   controls are used to pause, **Then** playback stops.

---

### User Story 4 - Find a bookmark quickly (Priority: P4)

The listener has hundreds of bookmarks. They type part of a name, a frequency or a mode into a
search box at the top, and the list immediately narrows to matching bookmarks. Tapping a result
plays it as usual.

**Why this priority**: With a long list (about 300 bookmarks in practice), scrolling to a station
is slow on a phone. The other stories work without it.

**Independent Test**: With many bookmarks loaded, type a fragment of a name, then a frequency, then a
mode, and check that only matching bookmarks remain visible each time.

**Acceptance Scenarios**:

1. **Given** the list is shown, **When** the listener types "tower", **Then** only bookmarks whose
   name, band or mode contains "tower" remain, ignoring upper/lower case and accents.
2. **Given** the list is shown, **When** the listener types "145.5", **Then** bookmarks whose
   frequency, as displayed, contains "145.5" remain.
3. **Given** the listener types two words, e.g. "fm 98", **When** the list filters, **Then** only
   bookmarks matching both words remain.
4. **Given** nothing matches, **When** the listener finishes typing, **Then** the page says no
   bookmarks match and offers to clear the search.
5. **Given** a search is active, **When** the list refreshes (reload, receiver back online),
   **Then** the search stays applied.

---

### User Story 5 - One-tap station on the home screen (Priority: P5)

The listener pins a favourite station to their phone's home screen, each station with its own icon
and name. Opening that icon goes straight to the station and starts playing, connecting the
receiver and switching band if needed, without having to find the station in the list.

**Why this priority**: It turns a favourite station into a one-tap radio button. Everything else
works without it.

**Independent Test**: Pin a station, close the browser, open the home-screen icon, and confirm the
station plays. If the browser blocks sound on launch, confirm a single tap on the "Tap to listen"
button starts it.

**Acceptance Scenarios**:

1. **Given** a station is playing, **When** the listener chooses "Pin to home screen",
   **Then** the page shows how to add it to the home screen, and the added icon carries the station's
   name.
2. **Given** a pinned icon, **When** the listener opens it and the browser allows sound on launch,
   **Then** the station starts playing without any further tap.
3. **Given** a pinned icon, **When** the listener opens it and the browser blocks sound on launch,
   **Then** one large "Tap to listen to <station>" control is shown, and one tap starts playback.
4. **Given** a pinned icon whose bookmark was since renamed or deleted in OpenWebRX, **When** it is
   opened, **Then** the page says the pinned station no longer exists and shows the normal list.
5. **Given** a pinned icon is opened while the receiver is offline, **When** the receiver becomes
   reachable, **Then** the station starts (or the tap-to-listen control appears) without reloading.

---

### Edge Cases

- The receiver is offline or unreachable when the page is opened: a clear message is shown
  and the page retries without needing a reload.
- The receiver becomes unreachable while playing: playback stops, the listener sees an error
  and can tap the bookmark again to retry.
- The receiver has no bookmarks: the page says so and explains where bookmarks are managed.
- A bookmark's frequency is outside the range the receiver is currently tuned to cover:
  SimpleSdr switches the receiver to a band/profile that covers it, then plays it. This also
  changes the band for anyone else using that receiver at the time.
- A bookmark's frequency is not covered by any of the receiver's bands/profiles: it is shown but
  marked as not playable.
- Someone else switches the receiver to another band while a SimpleSdr listener is playing:
  playback of the now-uncovered bookmark stops with an explanatory message.
- SimpleSdr is opened through the reverse proxy or the Cloudflare tunnel rather than directly:
  the list, playback and background listening behave exactly as on the local network.
- A bookmark uses a mode the app cannot turn into audio (e.g. a digital data mode): it is shown
  but marked as not playable.
- Two people open SimpleSdr at once and pick different bookmarks: each hears their own choice
  as long as both are within the receiver's current coverage.
- The phone's browser blocks audio until the user interacts: playback only ever starts from a tap,
  so this never leaves the listener with a silent "playing" state.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST show a list of bookmarks, each with its name, frequency and mode.
- **FR-002**: Bookmarks MUST be the bookmarks already defined in the user's OpenWebRX, across all
  of its bands/profiles, not only the band it is currently tuned to. SimpleSdr keeps no bookmark
  list of its own.
- **FR-003**: Users MUST be able to start playback of a bookmark with a single tap.
- **FR-004**: System MUST play only one bookmark at a time per listener; starting another stops
  the current one.
- **FR-005**: Users MUST be able to stop playback with a single tap.
- **FR-006**: Users MUST be able to change playback volume from the page.
- **FR-007**: System MUST show the playback state of the selected bookmark: connecting, playing,
  stopped or error.
- **FR-008**: System MUST show a clear message when the receiver cannot be reached, and recover
  automatically when it becomes reachable again.
- **FR-009**: The page MUST be fully usable on a phone screen 360 px wide in portrait, without
  horizontal scrolling or zooming.
- **FR-010**: The page MUST work in current Safari on iOS and current Chrome on Android, and in
  current desktop browsers.
- **FR-011**: The app MUST be installable on a Raspberry Pi with a single container start
  command, with the receiver's address supplied as configuration.
- **FR-012**: The app MUST NOT reveal OpenWebRX administrator credentials to the browser.
- **FR-013**: The app MUST NOT receive or process radio audio when no listener is playing.
- **FR-014**: The bookmark list MUST reflect bookmark changes made in OpenWebRX within one page
  reload.
- **FR-015**: When a tapped bookmark lies outside the receiver's current band, the system MUST
  switch the receiver to a band/profile covering it before playing.
- **FR-016**: Playback MUST continue while the phone screen is locked or the browser is in the
  background, and MUST be controllable (at least pause/stop) from the phone's lock-screen media
  controls, showing the bookmark name there.
- **FR-017**: The list MUST group or label bookmarks by band so the listener can find them.
- **FR-023**: Each bookmark MUST have a link that opens the page and starts that bookmark. Adding that
  link to the home screen MUST create a separate shortcut named after the bookmark, which opens
  that link. Opening it MUST start playback automatically where the browser allows sound on launch.
  Otherwise it MUST show a single tap-to-listen control (constitution II).
- **FR-022**: The page MUST offer a search box that, as the listener types, filters the list to
  bookmarks whose name, displayed frequency, mode or band contains every entered word
  (case- and accent-insensitive). Bands with no matches are hidden, and a "no matches" message
  with a way to clear the search is shown when nothing matches.
- **FR-018**: The project MUST publish a stack definition that can be deployed unchanged as a
  Portainer stack (pasted into the web editor or pulled from the Git repository), with all
  settings supplied as stack environment variables.
- **FR-019**: The app MUST work when served behind the user's existing Caddy reverse proxy over
  HTTPS, both on its own hostname and under a path prefix (e.g. `/radio/`), and the project MUST
  publish a ready-to-use Caddy configuration snippet for it.
- **FR-020**: The app MUST work when exposed through a Cloudflare Tunnel, and the project MUST
  publish the configuration and setup steps for it.
- **FR-021**: When exposed beyond the home network, access control is provided by the proxy layer
  (e.g. Caddy basic authentication or Cloudflare Access); the app MUST keep working when such
  protection is in front of it, and the published configuration MUST include an example of it.
- **FR-024**: When OpenWebRX's data folder is not available and an OpenWebRX admin login is
  configured, the system MUST list every bookmark by reading OpenWebRX's own bookmark editor with
  that login. The login MUST stay on the server (never logged, never sent to the browser). If the
  login fails, the list MUST fall back to the current band and say why.

### Key Entities

- **Bookmark**: A named station the listener can play. Attributes: name, frequency, demodulation
  mode (e.g. AM, FM, wide FM, USB, LSB), and whether it is currently playable.
- **Receiver**: The OpenWebRX instance SimpleSdr connects to. Attributes: address, reachability,
  and the band(s)/profile it currently covers.
- **Listening session**: One listener's current playback. Attributes: selected bookmark, state
  (connecting, playing, stopped, error), volume.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: From opening the page on a phone, a listener hears a chosen station in under
  10 seconds with no more than 2 taps (open page, tap bookmark).
- **SC-002**: After tapping a bookmark, audio starts within 5 seconds in 95 % of attempts on the
  home network.
- **SC-003**: A station plays for 30 minutes without dropping out on the home Wi-Fi.
- **SC-004**: A first-time user identifies which station is playing and stops it without
  instructions.
- **SC-005**: Installing on a Raspberry Pi takes one configuration edit and one start command,
  or one Portainer stack deployment.
- **SC-007**: Making the app reachable through Caddy or Cloudflare takes only copying the published
  configuration and changing the hostname.
- **SC-006**: While one listener is playing, the Raspberry Pi remains responsive and OpenWebRX
  keeps working normally for its own users.

## Assumptions

- The user already runs a working OpenWebRX receiver reachable from the Pi over the local network;
  it may run on the same Pi.
- SimpleSdr has no login of its own. On the home network it is open; when reached through Caddy or
  Cloudflare, the proxy layer provides authentication (FR-021).
- A handful of simultaneous listeners (up to about 3) is enough.
- Only audio is in scope: no waterfall, spectrum, decoders, recording or tuning to arbitrary
  frequencies.
- Bookmark creation and editing is done in OpenWebRX's own interface; SimpleSdr only displays
  and plays them.
- The user is usually the only person using the receiver, so switching its band on demand is
  acceptable.
- SimpleSdr can read OpenWebRX's bookmark and band definitions, either because it runs on the same
  Pi with access to OpenWebRX's data, or through the receiver's network interface.
- Caddy is already installed on the Pi (outside Docker); Portainer manages the Docker host.
  Cloudflare, if used, is an alternative way in, not a requirement.
- Bookmarks in modes that do not produce listenable audio are displayed but not playable.

## Clarifications

### Session 2026-12-14

- Q: Where does the bookmark list come from? → A: OpenWebRX's own bookmarks, across all bands/profiles.
- Q: Bookmark outside the current band? → A: Switch the receiver's band/profile and play it.
- Q: Must audio continue with the screen locked / in background? → A: Yes, required.
- Added by user: publish what is needed to deploy as a Portainer stack and to expose it via the
  existing Caddy reverse proxy or Cloudflare (FR-018 to FR-021).
- Added by user: a search over the bookmark list (User Story 4, FR-022).
- Added by user: pin a station to the home screen so it starts directly (User Story 5, FR-023).
- Added by user: when OpenWebRX's data folder can't be mounted, read all bookmarks through an
  OpenWebRX admin login supplied in configuration (FR-024).
