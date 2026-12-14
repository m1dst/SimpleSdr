# SimpleSdr through a Cloudflare Tunnel

1. **Create the tunnel.** In Cloudflare Zero Trust, go to **Networks → Tunnels → Create a tunnel**
   and pick the *Cloudflared* type. Copy the token from the install command, the long string after
   `--token`.
2. **Add a public hostname.** Under **Public Hostname → Add**, enter for example
   `radio.example.com`, with:
   - **Service type:** `HTTP`
   - **URL:** `host.docker.internal:8080`

   If you'd rather go through Caddy, use Caddy's local address instead.
3. **Protect it with Access.** Go to **Access → Applications → Add an application → Self-hosted**
   and use the same hostname. Add a policy, such as *Emails* = your address, with the one-time PIN
   login. SimpleSdr has no login of its own, so **don't skip this step** if the hostname is public.
4. **Deploy the tunnel.** Deploy `docker-compose.cloudflared.yml` as a Portainer stack with the
   environment variable `TUNNEL_TOKEN=<token>`, or run
   `TUNNEL_TOKEN=... docker compose -f docker-compose.cloudflared.yml up -d`.
5. **Test it.** Open `https://radio.example.com` on your phone over mobile data. Log in with
   Access once, then tap a bookmark.

## Notes

- **Streaming:** the audio stream sends data continuously, so Cloudflare's timeouts don't cut it
  off. SimpleSdr sends `Cache-Control: no-store`, so nothing is cached at the edge.
- **Already using cloudflared on the Pi?** Add the public hostname to your existing tunnel instead
  of deploying this stack.
- **Cloudflare's terms:** they limit serving large amounts of audio or video on the free plan.
  One personal listener at about 96 kbps is small, but you're responsible for judging that. Caddy
  with a password, or a VPN such as Tailscale, avoids the question.
