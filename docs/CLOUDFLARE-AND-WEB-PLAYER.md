# Access & Network

The stack can be reached remotely through a Cloudflare Tunnel or an existing
reverse proxy. Configure canonical addresses and tunnel settings on the
portal's **Access & Network** page. Expose only the endpoints your clients
need, and keep the setup portal (`:8088`) private.

## Cloudflare Tunnel

`cloudflared` runs on the stack's private Docker network whenever
`AIO_TUNNEL_REPLICAS=1` (derived automatically when `CLOUDFLARE_TUNNEL_TOKEN` is
non-empty, or `0` when cleared). In the Cloudflare Zero Trust dashboard, create a
Cloudflare Tunnel and save its connector token in the portal or in `.env`:

```dotenv
CLOUDFLARE_TUNNEL_TOKEN=your-tunnel-token
AIO_TUNNEL_REPLICAS=1
```

Start or reconcile the stack:

```sh
docker compose up -d
```

In the tunnel's public-hostname settings, add a hostname and route it to
`http://transcoder:3001`. Cloudflared is on the same Docker network, so use the
service name and container port rather than the host port. Routing through
`transcoder:3001` keeps all AIOStreams routes working while also providing:

- automatic browser/TV transcoding fallback when needed,
- same-origin AIOMetadata poster proxying at `/poster/...` (and `/aiometa/...`)
  so HTTPS pages avoid Mixed Content and LAN-IP timeouts, and
- CORS-safe server-side proxying for redirected `/jellyfin/Items/.../Images/...`
  thumbnails.

Save the hostname. Do not create a public hostname for the portal.

If remote Stremio clients also need AIOMetadata catalogs directly, you can
either point them at `https://your-host/aiometa/` or add a separate hostname
routed to `http://aiometadata:4005`. For web-player-only use, expose only the
single hostname to `http://transcoder:3001`.

Set the public AIOStreams address in the portal (or `BASE_URL`) to the HTTPS
hostname clients will use, then choose **Connect my stack** so generated
manifests and stream links use that address. For native Stremio installs, also
set the AIOMetadata public address when configuring its addon.

## Existing reverse proxy

Point the proxy to the AIOStreams host port (default `3001`) and enable
WebSocket support and long-lived streaming responses. If publishing AIOMetadata,
proxy its host port (default `4005`) separately. Configure TLS at the proxy and
use the matching HTTPS addresses in the portal.

The optional embedded web player is served by AIOStreams. Its endpoint is
`/jellyfin/web/` when enabled, and `AIO_ROOT_REDIRECT_TO_PLAYER` (`true` by
default) controls whether the AIOStreams root route `/` redirects to the
player; the setup portal remains a separate administrative service. For
per-person profiles created under **People**, `your-server/<alias>` routes to
`/u/<alias>/web/` for the web player and `/u/<alias>/manifest.json` serves
their Stremio install link.

## Network and provider notes

The tunnel is an outbound connection, so it does not require opening inbound
router ports. This does not make the portal safe to publish: keep port `8088`
private. Internal host ports bind to loopback by default; changing
`INTERNAL_BIND_IP` can expose them to the LAN or internet.

AIOStreams includes BuiltinProxy support. Whether a stream is proxied depends on
the active AIOStreams configuration and upstream provider behavior; do not treat
it as a guarantee against account restrictions or provider policy enforcement.
