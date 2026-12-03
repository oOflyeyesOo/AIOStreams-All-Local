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

### Proxmox VE LXC (Automated Shared-GPU Container)

On a **Proxmox VE 8 or 9** host (`root`), use the single-file installer from
[DockTun](https://github.com/oOflyeyesOo/docktun) to create an **unprivileged
(`keyctl=1,nesting=1,firewall=1`) LXC container** with Docker CE, **shared GPU
passthrough**, OpenSSH/Fail2ban/UFW + `DOCKER-USER` hardening, and
pre-installed DockTun + AIOStreams readiness:

```sh
bash -c "$(curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/docktun/main/scripts/proxmox-lxc.sh)" -- \
  --docktun-port 8081 \
  --aio-repo https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
```

- **Shared GPU without `vfio-pci`:** Concurrently shares NVIDIA (`nvidia-container-toolkit` CDI + per-CTID pre-start hook), Intel `i915`/`xe` (`vainfo`/QSV), and AMD (`/dev/dri` + `/dev/kfd`) GPUs across multiple LXCs, with optional `--with-wolf-input` passthrough for Wolf/Purah game streaming.
- **Networking & security:** Keeps AppArmor confined by default, uses `"userland-proxy": false` (use `127.0.0.1` instead of `localhost` for loopback reverse-proxy targets) and `"default-address-pools"`, isolates Docker ingress in UFW `DOCKER-USER` to trusted LAN subnets, runs DockTun on `--docktun-port 8081` (leaving `8080` free for StremThru/Wolf Den) with automatic `http://docktun.local` mDNS (`--no-zeroconf` to opt out), and supports `--doctor <ctid>` and `--template-hygiene`.
- **`.env` inside `/opt/docktun/projects/aiostreams`:** Run `SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init` before `docker compose --profile core up -d --build` (or use `cp -n .env.generated .env && chmod 0600 .env`, which pre-generates all 6 unique secret keys and preserves saved `data/`). Inside unprivileged LXCs, deploy Source Compose or `compose.manager.yml` rather than the `--privileged` Docker-in-Docker `aiostreams-aio` image. See the [Proxmox LXC guide](https://github.com/oOflyeyesOo/docktun/blob/main/docs/proxmox-lxc.md) for all flags and Nginx/GPU snippets.

## Before exposing it remotely

The three primary user-facing host ports are portal `8088`, AIOStreams `3001`,
and AIOMetadata `4005`. Only the two addon ports (`3001` and `4005`) are
intended for public remote ingress. Keep the administrative portal (`8088`) on
a trusted network and firewall it from the public internet. Other internal
service ports bind to loopback by default. See
[Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) before configuring public ingress.

More detail is available in the [documentation index](docs/README.md), including
[safe benchmarking](docs/BENCHMARKING.md).
