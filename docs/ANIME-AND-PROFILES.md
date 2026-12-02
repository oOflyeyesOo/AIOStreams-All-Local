# Anime options

Anime support is composed from optional metadata and source integrations; it is
not a separate player application.

## Metadata and catalogs

AIOMetadata is part of the `core` profile. The example configuration selects
`tamtaro-aiometadata-with-anime.json`, which provides anime-oriented catalogs.
The available catalogs and metadata depend on the selected AIOMetadata template
and the upstream service.

Anime Kitsu is an optional service in the `anime` and `scrapers` profiles. The
`anime` profile also starts the self-hosted Jikan API and its MongoDB database.
The example `.env` points metadata requests to the public Tenrai API. To use the
local Jikan service instead, set `JIKAN_API_BASE=http://jikan-api:8080/v4`.

## Optional search sources

The setup portal includes an **Anime Sources** option. It is disabled by default
(`ENABLE_ANIME_SOURCES=false`). Enabling it adds configured anime-oriented
sources to the AIOStreams profile; those sources depend on third-party
availability and may change search latency or results.

## Enable services

To add the local anime services to the default core deployment, set this in
`.env`:

```dotenv
COMPOSE_PROFILES=core,anime
JIKAN_API_BASE=http://jikan-api:8080/v4
```

Then recreate the stack:

```sh
docker compose up -d
```

For exact profile membership, see [Compose services and profiles](../COMPOSE.md).
Templates are stored under `templates/aiometadata-configs/` and
`templates/setup-templates/`; the portal is the recommended way to choose and
apply them.
