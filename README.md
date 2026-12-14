# SimpleSdr

A tiny web app for your phone. It lists the bookmarks from your
[OpenWebRX](https://github.com/jketterl/openwebrx) receiver (also works with OpenWebRX+), and you tap
one to listen. Audio keeps playing with the screen locked, and you can pause it from the lock screen.

- One Docker container for a Raspberry Pi (arm64, armv7) or a PC (amd64).
- Shows **all** your OpenWebRX bookmarks, grouped by band, with a search box (name, frequency,
  mode or band; `?q=airband` in the URL pre-fills it). Bookmarks in another band switch the
  receiver automatically.
- **Pin a station to your home screen:** while it plays, tap 📌 and follow the steps. Each station
  gets its own icon, and opening it starts that station (switching band if needed). On Android the
  sound starts by itself. iPhone/iPad Safari always needs one tap to start sound, so you get one big
  "Tap to listen" button.
- Works on its own port, behind **Caddy** (own hostname or a `/radio/` path), or through a
  **Cloudflare Tunnel**.
- No accounts. When it is reachable from the internet, protection comes from Caddy or Cloudflare
  Access.

> **Heads-up:** switching band changes the band for *everyone* listening to that OpenWebRX. That
> is usually fine for a personal receiver.

## How it works

```
phone ──HTTP (MP3 stream)──▶ SimpleSdr ──websocket──▶ OpenWebRX ──▶ SDR
                               │
                               └── reads bookmarks.json + settings.json (read-only)
```

When you tap a bookmark, SimpleSdr:

1. connects to OpenWebRX the same way its web page does,
2. switches band if needed and tunes,
3. turns the audio into a normal MP3 stream that the phone plays like internet radio.

It only connects while someone is listening, and disconnects 15 s after you stop.

## Try it first (demo mode, no radio needed)

Demo mode runs the app against a built-in fake OpenWebRX. You get three bands of made-up
bookmarks, and each station plays its own test tone. You can try the list, search, band switching,
lock-screen controls and pinning on your phone before you set anything up.

With Docker (any PC, or the Pi):

```bash
docker run --rm -p 8080:8080 ghcr.io/m1dst/simplesdr python -m simplesdr.demo
```

Or from a checkout (needs `lame` or `ffmpeg` on PATH):

```bash
pip install -e . && python -m simplesdr.demo      # PORT=9000 to use another port
```

It prints the addresses to open. On your phone, use the one for your Wi-Fi network (e.g.
`http://192.168.1.20:8080/`). On Windows, allow Python through the firewall when asked.

Over plain `http://` on your home network, some phone features are limited: Android may offer only
a shortcut instead of a full app icon, and auto-start from a pinned icon may need a tap. Behind
Caddy with `https://` everything works as described above.

## Install

### 1. Let SimpleSdr see all your bookmarks

OpenWebRX only shares the *current* band's bookmarks over the network. To list every band,
SimpleSdr needs one of these:

- **a) OpenWebRX's data folder** (best when OpenWebRX runs on the same Pi). SimpleSdr reads
  `bookmarks.json` and `settings.json` from it, read-only. See the table below.
- **b) An OpenWebRX admin login** (works when OpenWebRX is on another machine). Set
  `OWRX_ADMIN_USER` and `OWRX_ADMIN_PASSWORD`. SimpleSdr logs in like you do and reads the list from
  OpenWebRX's bookmark editor. The password stays on the server and is never sent to the phone.
  Notes: an OpenWebRX update could change that page; on OpenWebRX+ the shared sets in
  `bookmarks.d` aren't included, and logins must come from your local network unless remote
  configuration is allowed.

If both are set, the data folder is used.

| OpenWebRX installed… | Data folder on the Pi |
|---|---|
| as a package (apt) | `/var/lib/openwebrx` |
| in Docker with a named volume | `/var/lib/docker/volumes/<volume>/_data` (find the volume name with `docker volume ls`) |
| in Docker with a bind mount | the host folder you mounted to `/var/lib/openwebrx` |

If you use neither, SimpleSdr still works, but it only lists the bookmarks of the band the receiver
is on right now.

### 2a. Portainer stack

1. Go to **Stacks → Add stack**, and choose one of these:
   - **Web editor:** paste [docker-compose.yml](docker-compose.yml). This needs a published image;
     see *Image* below.
   - **Repository:** use this Git repo's URL with compose path `docker-compose.build.yml`. Portainer
     then builds the image on the Pi, so no registry is needed.
2. Under **Environment variables → Advanced mode**, paste [stack.env.example](stack.env.example)
   and adjust it. At minimum set `OWRX_URL` and `OWRX_DATA_HOST_PATH`.
3. Click **Deploy the stack** and open `http://<pi>:8080` on your phone.

### 2b. Plain Docker Compose

```bash
cp stack.env.example .env       # edit OWRX_URL and OWRX_DATA_HOST_PATH
docker compose up -d            # or: docker compose -f docker-compose.build.yml up -d --build
docker logs simplesdr           # shows e.g. "loaded 42 bookmarks, 6 profiles"
```

### Image

The GitHub workflow in [.github/workflows/image.yml](.github/workflows/image.yml) runs the tests.
It then publishes `ghcr.io/m1dst/simplesdr:latest` for amd64, arm64 and armv7 on every
push to `main`.

The compose file uses this image by default. GHCR makes a newly published package private, so
after the first publish set it to public under the package's **Package settings → Change
visibility**. Otherwise, add GHCR credentials to Portainer under **Registries**.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `OWRX_URL` | `http://host.docker.internal:8073` | Your OpenWebRX. `host.docker.internal` means "this Pi". |
| `OWRX_DATA_HOST_PATH` | `/var/lib/openwebrx` | Host folder with OpenWebRX's `bookmarks.json` and `settings.json` (compose only) |
| `OWRX_ETC_HOST_PATH` | `/etc/openwebrx` | OpenWebRX+ `bookmarks.d` sets. Uncomment the mount in the compose file to use it. |
| `OWRX_MAGIC_KEY` | *(empty)* | OpenWebRX+ magic key, only needed for locked profiles. Never sent to the browser. |
| `OWRX_ADMIN_USER` / `OWRX_ADMIN_PASSWORD` | *(empty)* | OpenWebRX admin login, used to list all bookmarks when the data folder isn't mounted. Set both or neither. Never sent to the browser. |
| `SIMPLESDR_BIND` | `0.0.0.0` | Set to `127.0.0.1` to allow access only via Caddy or cloudflared on the Pi |
| `SIMPLESDR_PORT` | `8080` | Port on the Pi |
| `AUDIO_BITRATE` | `96k` | MP3 bitrate for the phone |
| `GRACE_SECONDS` | `15` | How long the receiver connection stays open after you stop |
| `LOG_LEVEL` | `INFO` | `DEBUG` for troubleshooting |
| `ENCODER_PATH` | *(auto)* | MP3 encoder binary; default finds `lame` (in the image), then `ffmpeg` |

## Reverse proxy

### Caddy (already on your Pi)

Copy one variant from [deploy/caddy/Caddyfile.example](deploy/caddy/Caddyfile.example) into your
Caddyfile and reload Caddy. There are two variants:

- **Own hostname:** `radio.example.com { reverse_proxy 127.0.0.1:8080 { flush_interval -1 } }`
- **Path prefix:** use `handle_path /radio/* { … }` inside an existing site. The app needs no
  prefix setting because all its links are relative.

**Caddy installed on the Pi** (apt or binary): use the example as it is, with `reverse_proxy
127.0.0.1:8080`, and reload with `sudo systemctl reload caddy`.

**Caddy running in Docker:** inside the Caddy container, `127.0.0.1` is Caddy itself, so it
can't reach SimpleSdr that way. Put both on the same Docker network instead:

1. Find Caddy's network:
   `docker inspect <caddy-container> --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}'`.
   If it only shows `bridge`, create one (`docker network create caddy`), and add it to Caddy's own
   compose/stack so it stays after a redeploy.
2. Deploy SimpleSdr with [docker-compose.caddy.yml](docker-compose.caddy.yml) instead of
   `docker-compose.yml`, and set `CADDY_NETWORK` to that network's name.
3. In the Caddyfile write `reverse_proxy simplesdr:8080`, then
   `docker exec <caddy-container> caddy reload --config /etc/caddy/Caddyfile`.

Keep `flush_interval -1`. Without it, Caddy may hold back the live audio. For a password, add the
`basic_auth` block from the example and create the hash with `caddy hash-password`.

iOS home-screen web apps can be awkward with basic auth. If so, use the page in Safari, or use
Cloudflare Access.

### Cloudflare Tunnel

See [deploy/cloudflared/README.md](deploy/cloudflared/README.md). In short: create a tunnel, point
a public hostname at `http://host.docker.internal:8080`, protect it with Cloudflare Access, and
deploy [docker-compose.cloudflared.yml](deploy/cloudflared/docker-compose.cloudflared.yml) as a
second stack.

## OpenWebRX+ notes

- **Bot ban:** OpenWebRX+ bans an IP for 12 hours after many fast reconnects or band switches. All
  SimpleSdr traffic comes from your Pi's IP, so SimpleSdr reuses one connection per phone and
  spaces band switches at least 5 s apart. Tapping through bookmarks normally is fine.
- **Locked profiles** (`key_locked`) only switch if `OWRX_MAGIC_KEY` is set.
- **Stereo modes** (broadcast FM `bcfm`, DRM) are mixed down to mono.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Receiver offline" | Check `OWRX_URL` from inside the container: `docker exec simplesdr python -c "import urllib.request;print(urllib.request.urlopen('http://host.docker.internal:8073/status.json').read()[:80])"` |
| "Showing only the receiver's current band" | Neither the data folder nor the admin login works. Check `OWRX_DATA_HOST_PATH`, or `OWRX_ADMIN_USER`/`OWRX_ADMIN_PASSWORD`; the banner says why the login failed. |
| "Receiver refused connection: Too many clients" | Raise `max_clients` in the OpenWebRX settings |
| "Receiver did not switch band" | The profile is locked (OpenWebRX+). Set `OWRX_MAGIC_KEY`. |
| Pinned icon says the station "no longer exists" | The bookmark was renamed, retuned or deleted in OpenWebRX (its link is based on name, frequency and mode). Pin it again. |
| "No audio from receiver" | The SDR may be busy or failing. Check OpenWebRX's own page. Digital voice modes produce no audio without a signal. |
| Audio starts late or stutters through Caddy | Make sure `flush_interval -1` is set |

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[test]"   # needs lame or ffmpeg on PATH for the stream tests
pytest                                                    # no receiver needed: uses a fake OpenWebRX
OWRX_URL=http://my-pi:8073 OWRX_DATA_DIR=./sample-data python -m simplesdr
```

The design documents (spec, plan, research, contracts) are in
[specs/001-bookmark-radio-player/](specs/001-bookmark-radio-player/). The project was designed with
[Spec Kit](https://github.com/github/spec-kit).
