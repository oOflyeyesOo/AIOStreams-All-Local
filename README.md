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
last command. The setup script creates `.env` and generates missing internal
credentials. When the containers start, open **http://localhost:8088**, enter
the provider details you use, and select **Connect my stack**.

### Prebuilt all-in-one with Docker Run

The published appliance image starts the full service stack inside one
container. Create a private `.env` with the required settings and unique
secrets described in [the Docker Run guide](DEPLOYMENT.md#all-in-one-docker-run),
then run:

```sh
docker run -d --name aio-stack --privileged --restart unless-stopped --env-file .env -p 127.0.0.1:8088:8088 -p 3001:3001 -p 4005:4005 -v aio-data:/data ghcr.io/ooflyeyesoo/aiostreams-aio:latest
```

This needs no repository checkout, but it does require `--privileged` for its
nested Docker engine. Docker Compose does not generate a host `.env`; the image
persists application settings in `aio-data` but does not generate fresh secret
values. For the full requirements and security trade-offs, see the linked guide.

## Before exposing it remotely

The three primary user-facing host ports are portal `8088`, AIOStreams `3001`,
and AIOMetadata `4005`. Only the two addon ports (`3001` and `4005`) are
intended for public remote ingress. Keep the administrative portal (`8088`) on
a trusted network and firewall it from the public internet. Other internal
service ports bind to loopback by default. See
[Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) before configuring public ingress.

More detail is available in the [documentation index](docs/README.md), including
[safe benchmarking](docs/BENCHMARKING.md).
