# AIOStreams All Local

Self-hosted AIOStreams and AIOMetadata, configured in one portal.

## Features

- **One setup portal:** configure providers, catalogs, network addresses, and
  generate the manifest URL to install in Stremio.
- **Unified stream search:** AIOStreams combines the providers and sources you
  enable, then filters, deduplicates, and ranks the results. Configure debrid,
  torrent indexers, Usenet, or a mix; availability depends on your accounts and
  selected profile. See [how streams flow](docs/STREAMING-PATH.md).
- **Separate catalog and stream paths:** AIOMetadata serves movie, series, and
  optional anime catalogs; AIOStreams resolves streams for a selected title.
  Add optional anime metadata services and catalog templates with the
  [anime guide](docs/ANIME-AND-PROFILES.md).
- **Choose how to watch:** install the generated addon in Stremio or use the
  optional AIOStreams web player. The portal can also create separate player
  profiles for invited users.
- **Keep it manageable:** Docker Compose profiles select optional services,
  while the portal provides service health, maintenance, and backup controls.

```mermaid
flowchart LR
  player["Stremio client"]
  metadata["AIOMetadata<br/>Catalogs and metadata"]
  aio["AIOStreams<br/>Stream search and ranking"]
  sources["Configured providers and services<br/>Indexers · debrid · Usenet"]
  player -->|"browse catalogs"| metadata
  player -->|"request streams"| aio
  aio --> sources
  sources -->|"candidate streams"| aio
  aio -->|"filtered stream results"| player
```

**Detailed guides:** [Deployment](DEPLOYMENT.md) · [Docker Run appliance requirements](DEPLOYMENT.md#all-in-one-docker-run) · [Services and profiles](COMPOSE.md) · [Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) · [Anime options](docs/ANIME-AND-PROFILES.md) · [Backups and troubleshooting](docs/OPERATIONS.md)

## Get started

You need Docker Engine (or Docker Desktop) with the Docker Compose v2 plugin
(v2.24+ recommended; the test configuration expects it), and Git. From a terminal:

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
./setup.sh start core
```

On Windows PowerShell, run `.\setup.ps1 -Start -Profile core` instead of the
last command. Both scripts run the dedicated `.env` setup container before
Compose starts; generated credentials stay in the private `.env` file. When the
containers start, open **http://localhost:8088**, enter the provider details you
use, and select **Connect my stack**.

For manual source Compose startup, generate `.env` first, then start the stack:

```sh
SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
docker compose --profile core up -d --build
```

### Prebuilt all-in-one with Docker Run

The published appliance image starts the full service stack inside one
container. It creates and persists its internal configuration and generates
unique internal service secrets on first boot. Set a unique `ADDON_PASSWORD`
and the URLs for your install, then run:

```sh
docker run -d --name aio-stack --privileged --restart unless-stopped -e ADDON_PASSWORD=replace-with-a-unique-password -e BASE_URL=http://localhost:3001 -e AIOMETADATA_HOST=http://localhost:4005 -p 127.0.0.1:8088:8088 -p 3001:3001 -p 4005:4005 -v aio-data:/data ghcr.io/ooflyeyesoo/aiostreams-aio:latest
```

This needs no repository checkout, but it does require `--privileged` for its
nested Docker engine. Replace the password placeholder. Docker stores
environment values in container metadata; use a private `--env-file` if you
don't want a literal password in shell history. The `aio-data` volume retains
the generated secrets and application settings. For requirements and
trade-offs, see the linked guide.

### Proxmox VE LXC (Unprivileged Container)

On **Proxmox VE 8 or 9**, run the standard Source Compose deployment inside an **unprivileged (`unprivileged: 1`) LXC container** rather than the `--privileged` Docker-in-Docker `aiostreams-aio` appliance image:

- **LXC features & Docker:** Enable `nesting=1,keyctl=1` (and `firewall=1` if using host/CT firewalling). Keep `/dev/net/tun` passed through if using tunnel/VPN integrations, and on older ZFS hosts ensure `containerd` does not stall probing `/dev/zfs` (PVE 8.1+ supports native `overlay2` inside unprivileged LXCs).
- **Shared GPU passthrough (no `vfio-pci`):** Keep the host GPU driver on Proxmox and pass device nodes concurrently into the LXC (`dev[n]` with `video`/`render` GIDs for `/dev/dri` Intel `i915`/`xe` or AMD, or NVIDIA device nodes + `nvidia-container-toolkit` with `no-cgroups=true` / CDI).
- **`.env` & network isolation:** Clone this repository inside the LXC, generate `.env` first (`SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init`), and launch with `docker compose --profile core up -d --build` (or `./setup.sh start core`). Keep `INTERNAL_BIND_IP=127.0.0.1` and use `127.0.0.1` (not `localhost`) if local Nginx/Caddy proxies to `3001`/`4005` cleanly.

## Before exposing it remotely

The three primary user-facing host ports are portal `8088`, AIOStreams `3001`,
and AIOMetadata `4005`. Only the two addon ports (`3001` and `4005`) are
intended for public remote ingress. Keep the administrative portal (`8088`) on
a trusted network and firewall it from the public internet. Other internal
service ports bind to loopback by default. See
[Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) before configuring public ingress.

More detail is available in the [documentation index](docs/README.md), including
[safe benchmarking](docs/BENCHMARKING.md).
