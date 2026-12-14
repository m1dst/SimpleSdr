<!--
Sync Impact Report
- Version change: 1.1.0 → 1.2.0 (MINOR: principle II guidance materially expanded)
- Modified principles: II. Mobile-First Listening. Playback may also start from opening a pinned
  station shortcut. When the browser blocks that, a single tap-to-play control is required.
- Added sections: none
- Removed sections: none
- Templates requiring updates: none (templates read the constitution at runtime)
- Follow-up TODOs: none
-->

# SimpleSdr Constitution

## Core Principles

### I. Simplicity First

SimpleSdr does one job: show a list of bookmarks and play the selected one.

- Every feature MUST serve "pick a bookmark, hear the audio". Waterfalls, spectrum displays,
  decoders, user accounts and recording are out of scope unless a constitution amendment adds them.
- The project MUST ship as one container image with the fewest moving parts that meet the spec.
- A new runtime dependency MUST be justified in the plan's Complexity Tracking table when
  the standard library or the browser can do the job.

Rationale: a small hobby tool stays maintainable only if scope and dependencies stay small.

### II. Mobile-First Listening

- The UI MUST be usable one-handed on a phone screen 360 px wide with no horizontal scrolling.
- Tap targets MUST be at least 44 × 44 CSS px.
- Playback MUST work in current Safari on iOS and Chrome on Android, within the browsers'
  autoplay rules. Audio starts only from a user action: tapping a bookmark, or opening a pinned
  station shortcut. If the browser blocks sound on launch, the page MUST show one large
  tap-to-play control. It MUST NEVER show a silent "playing" state, and MUST NOT try to work
  around the browser's rules.
- The page MUST NOT need a native app, plugin or account.

Rationale: the phone is the main way the user will listen.

### III. Pi-Friendly Footprint

- The image MUST build and run on Raspberry Pi hardware (linux/arm64; linux/arm/v7 where feasible)
  as well as linux/amd64 for development.
- With one listener, the service SHOULD use under 25 % of one Pi 4 core and under 150 MB RAM.
- The service MUST NOT start receiving or processing radio audio when nobody is listening.

Rationale: the Pi often runs OpenWebRX itself, so SimpleSdr must not starve it.

### IV. OpenWebRX Is the Source

- SimpleSdr MUST talk to an unmodified OpenWebRX through the interfaces its own web client uses.
- SimpleSdr MUST NOT require patches, plugins or configuration changes to OpenWebRX beyond
  what an ordinary admin does in OpenWebRX's own settings.
- Connection details (host, port) MUST come from configuration (environment variables), never
  from hard-coded values.

Rationale: OpenWebRX updates independently; the integration must survive its upgrades.

### V. Verifiable Behaviour

- Logic that parses or translates OpenWebRX data (bookmark lists, audio framing) MUST have
  automated tests that run without a live receiver, using recorded or synthetic fixtures.
- Each user story MUST have a written manual check against a real receiver in `quickstart.md`.
- Errors the user can hit (receiver offline, stream drops) MUST produce a visible message,
  not a silent failure.

Rationale: the radio is not always available, so tests must not depend on it.

## Deployment & Operational Constraints

- Delivery is a Docker image plus a `docker-compose.yml`; `docker compose up -d` on the Pi
  MUST be the whole install.
- The same compose file MUST deploy unchanged as a Portainer stack: every setting comes from
  environment variables with sensible defaults, and it MUST NOT depend on files that exist only
  in a local build context (use a published image or a Git-repository build).
- The container MUST run as a non-root user and expose a single HTTP port.
- The app MUST be reverse-proxy friendly: every URL it generates is relative, so it works on its
  own hostname or under a path prefix, and long-lived audio streams MUST survive Caddy and
  Cloudflare Tunnel (no reliance on behaviour those proxies buffer or break).
- The project MUST ship working Caddy and Cloudflare Tunnel examples alongside the compose file.
- The app has no accounts of its own. Exposure beyond the home network MUST be protected at the
  proxy layer (Caddy auth or Cloudflare Access). It MUST NOT expose OpenWebRX admin
  credentials to the browser.
- Logs go to stdout/stderr so `docker logs` is the only tool needed to troubleshoot.

## Development Workflow

- Work follows the Spec Kit flow: specify → clarify → plan → tasks → implement.
- Each plan MUST include a Constitution Check that names every principle above and either
  passes it or records the justified exception.
- A change is done when automated tests pass, the image builds for arm64, and the
  quickstart manual checks pass on a phone.

## Governance

This constitution overrides other project conventions. Amendments are made by editing this file
through `/speckit-constitution`, with a Sync Impact Report describing the change.

Versioning: MAJOR for removing or redefining a principle, MINOR for adding a principle or
materially expanding guidance, PATCH for wording fixes. Plans and task lists MUST be checked against
the current version before implementation begins.

**Version**: 1.2.0 | **Ratified**: 2026-12-14 | **Last Amended**: 2026-12-14
