# Anime options

Anime support is composed from optional metadata and source integrations; it is
not a separate player application.

## Metadata and catalogs

AIOMetadata is always on as part of the core stack. The example configuration selects
`tamtaro-aiometadata-with-anime.json`, which provides anime-oriented catalogs.
The available catalogs and metadata depend on the selected AIOMetadata template
and the upstream service.

`anime-meta` (extra anime catalogs and nicer title pages) and `jikan-api`
(Yomi — our lean self-hosted anime database) are optional services gated by
`AIO_ANIME_REPLICAS` (default `0`). With the toggle off,
anime metadata uses the public Tenrai API; with it on, requests go to your
local Yomi instead. The example `.env` points metadata requests to the public
Tenrai API (`JIKAN_API_BASE=https://api.tenrai.org/v4`). To use the local Yomi
service instead, set `JIKAN_API_BASE=http://jikan-api:8080/v4`.

## Optional search sources

The portal's **Extras** page includes an **Anime Support** switch that sets both
`AIO_ANIME_REPLICAS=1` and `ENABLE_ANIME_SOURCES=true` (and switches them back
to `0` / `false` when turned off). Catalog templates and metadata keys are
managed on **Catalog & playback**. Fresh installs default to off.

## Enable services and Jikan tuning

To enable the local anime services directly in `.env`:

```dotenv
AIO_ANIME_REPLICAS=1
ENABLE_ANIME_SOURCES=true
JIKAN_API_BASE=http://jikan-api:8080/v4
```

Optional self-hosted Jikan settings in `.env` (also configurable in **Tools → Stack tuning**):

- `JIKAN_RATE_LIMIT_DURATION` (`1`s) and `JIKAN_RATE_LIMIT_REQUESTS` (`60`) — API rate-limit window
- `JIKAN_MICRO_CACHING_ENABLED` (`true`) and `JIKAN_MICRO_CACHING_DURATION` (`10`s) — response micro-cache
- `JIKAN_API_MEM_LIMIT` (`384m`) and `ANIME_META_MEM_LIMIT` (`128m`) — container memory caps

Then recreate the stack:

```sh
docker compose up -d
```

For exact replica behavior, see [Compose services and optional replicas](../COMPOSE.md).
Templates are stored under `templates/aiometadata-configs/` and
`templates/setup-templates/`; the portal is the recommended way to choose and
apply them.
