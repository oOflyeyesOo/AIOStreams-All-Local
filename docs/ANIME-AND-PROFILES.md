# Anime options

Anime support is composed from optional metadata and source integrations; it is
not a separate player application.

## Metadata and catalogs

AIOMetadata is always on as part of the core stack. The example configuration selects
`tamtaro-aiometadata-with-anime.json`, which provides anime-oriented catalogs.
The available catalogs and metadata depend on the selected AIOMetadata template
and the upstream service.

Yomi (`yomi`) serves both the Jikan-compatible API and the `anime-meta`
addon. It is off by default. During setup, AIOMetadata uses
`http://yomi:8080/v4` if Yomi passes its health check, or the public Tenrai
endpoint otherwise. A custom `JIKAN_API_BASE` overrides automatic selection.

## Optional search sources

The portal's **Extras** page includes an **Anime Support** switch that sets both
`AIO_ANIME_REPLICAS=1` and `ENABLE_ANIME_SOURCES=true` (and switches them back
to `0` / `false` when turned off). Catalog templates and metadata keys are
managed on **Catalog & playback**. Fresh installs default to off.

## Enable and tune Yomi

To enable the local anime services directly in `.env`:

```dotenv
AIO_ANIME_REPLICAS=1
ENABLE_ANIME_SOURCES=true
```

Optional `.env` settings:

- `YOMI_MEM_LIMIT` (`256m`) caps memory for both the API and addon.
- `YOMI_INDEXER_ENABLED` (`false`) controls background indexing.
- `YOMI_TMDB_TOKEN` accepts a TMDB read access token, not a v3 API key.

Then recreate the stack:

```sh
docker compose up -d
```

For exact replica behavior, see [Compose services and optional replicas](../COMPOSE.md).
Templates are stored under `templates/aiometadata-configs/` and
`templates/setup-templates/`; the portal is the recommended way to choose and
apply them.
