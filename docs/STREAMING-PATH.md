# Streaming flow

The stack connects a player to AIOStreams for stream resolution and playback.
AIOMetadata provides catalogs and metadata; the other services are supporting
integrations selected by the active Compose profile and AIOStreams configuration.

```text
Stremio / web player
        |
        +--> AIOMetadata (catalogs and metadata, when installed)
        |
        +--> AIOStreams (manifest, stream search, optional player)
                    |
                    +--> configured providers and local services
                    |      Prowlarr, Zilean, StremThru, anime sources, etc.
                    |
                    +--> configured playback/proxy integrations
```

## What happens

1. The player requests catalogs from AIOMetadata if that addon is installed.
2. For a selected title, it requests streams from AIOStreams.
3. AIOStreams queries the sources enabled in the user's profile and applies its
   configured filtering and ranking.
4. Playback uses the URL returned by the selected source. Depending on the
   provider and configuration, traffic may pass through AIOStreams' BuiltinProxy.

The available sources vary with provider credentials, Compose profiles, and
changes made in the AIOStreams configurator. Prowlarr is used for torrent
indexers; Newznab and NNTP settings are configured directly in AIOStreams.

## Important limits

- A healthy container or a successful stream search does not prove that a
  particular stream will play.
- Public indexers, catalogs, and metadata services have their own uptime,
  rate-limit, and availability constraints.
- Proxying behavior is controlled by the active configuration and provider;
  it does not guarantee compliance with provider policies.
- Keep the setup portal private even when AIOStreams is available remotely.

For remote routing, see [Remote access](CLOUDFLARE-AND-WEB-PLAYER.md). For
installation and port details, see [Compose services and profiles](../COMPOSE.md).
