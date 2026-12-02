# AIOStreams All Local

A self-hosted Docker Compose setup centered on **AIOStreams** and **AIOMetadata**.
Use the setup portal to configure your providers, apply the stack configuration,
and install the generated manifest in Stremio. An optional AIOStreams web player
and supporting local services are included.

## Features

- Configure providers and generated Stremio manifests in one
  [setup portal](DEPLOYMENT.md).
- Combine optional debrid and Usenet sources with
  [AIOStreams](docs/STREAMING-PATH.md).
- Browse [AIOMetadata catalogs](docs/ANIME-AND-PROFILES.md), with optional anime services
  and an AIOStreams web player.
- Manage local services and backups with
  [Docker Compose](COMPOSE.md) and the [operations guide](docs/OPERATIONS.md).

**Detailed guides:** [Deployment](DEPLOYMENT.md) · [Services and profiles](COMPOSE.md) ·
[Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) ·
[Anime options](docs/ANIME-AND-PROFILES.md) ·
[Streaming flow](docs/STREAMING-PATH.md) ·
[Backups and troubleshooting](docs/OPERATIONS.md)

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

## Before exposing it remotely

The three primary user-facing host ports are portal `8088`, AIOStreams `3001`,
and AIOMetadata `4005`. Only the two addon ports (`3001` and `4005`) are
intended for public remote ingress. Keep the administrative portal (`8088`) on
a trusted network and firewall it from the public internet. Other internal
service ports bind to loopback by default. See
[Remote access](docs/CLOUDFLARE-AND-WEB-PLAYER.md) before configuring public ingress.

More detail is available in the [documentation index](docs/README.md), including
[safe benchmarking](docs/BENCHMARKING.md).
