# Anime options

Anime support is composed from optional metadata and source integrations; it is
not a separate player application.

## Metadata and catalogs

AIOMetadata is always on as part of the core stack. The example configuration selects
`tamtaro-aiometadata-with-anime.json`, which provides anime-oriented catalogs.
The available catalogs and metadata depend on the selected AIOMetadata template
and the upstream service.

`anime-kitsu`, `jikan-api` (Yomi — our lean self-hosted anime database), and
`anime-meta` (extra anime catalogs and nicer title pages) are optional
services gated by `AIO_ANIME_REPLICAS` (default `0`). With the toggle off,
anime metadata uses the public Tenrai API; with it on, requests go to your
local Yomi instead.

## Optional search sources

The setup portal includes an **Anime Support** switch that sets both
`AIO_ANIME_REPLICAS=1` and `ENABLE_ANIME_SOURCES=true` (and switches them back
to `0` / `false` when turned off). Fresh installs default to off.

## Enable services

To enable the local anime services directly in `.env`:

```dotenv
AIO_ANIME_REPLICAS=1
ENABLE_ANIME_SOURCES=true
JIKAN_API_BASE=http://jikan-api:8080/v4
```

Then recreate the stack:

```sh
docker compose up -d
```

For exact replica behavior, see [Compose services and optional replicas](../COMPOSE.md).
Templates are stored under `templates/aiometadata-configs/` and
`templates/setup-templates/`; the portal is the recommended way to choose and
apply them.
