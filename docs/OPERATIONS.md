# Operations, backups, and troubleshooting

## Keep credentials and admin access safe

- Keep the setup portal on a trusted network. Port `8088` is an administrative
  surface; do not route public player traffic to it.
- Keep provider credentials and generated secrets in `.env` or the portal.
  Never commit `.env`, `data/`, or backup archives.
- The `controller` mounts the host Docker socket and `portal` drives it over the
  internal control socket. Treat portal access as Docker Engine administrator access.
- Internal service ports bind to loopback by default. Changing
  `INTERNAL_BIND_IP` to `0.0.0.0` makes those ports reachable on all host
  interfaces; apply firewall rules before doing so.
- AIOStreams uses `SECRET_KEY` to encrypt saved configurations. Setup generates
  one for a fresh install and preserves the existing value when AIOStreams data
  is present. Keep the key with your backups; changing or losing it can make
  saved configurations undecryptable. Restore the original key rather than
  generating a replacement.

## Portal navigation and multi-user access

The portal is organized into eight pages:

- **Home** — stack readiness, manifest link, and playback test
- **Streaming** — debrid, Usenet, and optional streaming providers
- **Catalog & playback** — AIOMetadata templates, metadata/artwork keys, search sources, and playback preferences
- **Extras** — anime support and live TV options
- **Access & Network** — canonical `BASE_URL`, `AIOMETADATA_HOST`, and Cloudflare Tunnel settings
- **Services & Health** — **Services**, **Health**, and **Troubleshooting** views
- **People** — per-person profiles with short `/u/<alias>` links (`your-server/<alias>` opens their web player; `/u/<alias>/manifest.json` is their Stremio install link). **Locked** profiles only adjust their own languages/quality/tags; **Customizer** profiles can also add addons and change layout; neither gets portal access.
- **Tools** — **Maintenance**, **Import & export**, **Activity**, and **Stack tuning**

On stack apply, if `BTTRSUBS_MANIFEST_URL` is unset, `setup_stack.py` automatically configures **BttrSubs** via `/configure` (using `ADDON_PASSWORD` and any configured `OPENSUBTITLES_API_KEY`, `SUBDL_API_KEY`, `SUBSOURCE_API_KEY`, or `WYZIE_API_KEY`), saves `BTTRSUBS_MANIFEST_URL`, and wires it into AIOStreams.

## Backups and restore

The portal's **Tools → Maintenance** section can create, download, list, prune, and
restore stack backups. The default automated schedule is daily and the normal
rotation keeps seven archives (`BACKUP_KEEP_LAST=7`, configurable from `1` to `100`
in **Tools → Stack tuning** or `.env`). Backups are stored under `backups/` in a source
checkout and include sensitive configuration and database data.

Keep an additional copy outside the host. Before a major update, confirm that a
recent archive exists and that you can access it. Restoring an archive restores
configuration and data; restart the stack afterward. A backup is not a
replacement for a tested recovery process or a separate copy of the host's
storage.

The source checkout also provides:

```sh
./setup.sh backup
./setup.sh restore /path/to/aio-backup.tar.gz
```

On Windows, use the portal's backup and restore controls, or run:

```powershell
.\setup.ps1 -Backup
.\setup.ps1 -Restore -Archive "C:\path\to\aio-backup.tar.gz"
```

## Stack tuning and watchdog

Under **Tools → Stack tuning**, you can apply **Auto**, **4GB**, **8GB**, or **16GB+**
host RAM presets (or override individual `*_MEM_LIMIT` values for AIOStreams,
Zilean, FlareSolverr, AIOMetadata, PostgreSQL, Pictorium, Prowlarr, BttrSubs,
Yomi Anime Meta, LumiereDB, and Redis) and adjust runtime settings:

- `WATCHDOG_INTERVAL` — controller health-probe interval in seconds (`10`–`3600`, default `60`).
- `BACKUP_KEEP_LAST` — number of retained backup archives (`1`–`100`, default `7`).
- `LUMIERE_SEARCH_TIMEOUT_MS` (default `5000`), `LUMIERE_SEARCH_TTL_SECONDS` (default `86400`), and `LUMIERE_SEARCH_RESULT_LIMIT` (`1`–`50`, default `12`).
- `ZILEAN_CPU_LIMIT`, `ZILEAN_CPU_SHARES`, and `ZILEAN_MEM_LIMIT` — see [Zilean tuning](ZILEAN-TUNING.md).
- `YOMI_MEM_LIMIT` and `YOMI_INDEXER_ENABLED` — see [Anime options](ANIME-AND-PROFILES.md).

## Updates

Back up before updating. For source deployments:

```sh
git pull --ff-only
docker compose up -d --build
```

For a manager deployment, pull/redeploy the images with the same stack project
and named volumes. Preserve `.env` and all Compose volumes. Review upstream
release notes for image-specific database migrations; rollback is not guaranteed
for every upstream schema change.

## Troubleshooting

Check container state and recent logs:

```sh
docker compose ps
docker compose logs --tail=100 portal aiostreams
```

The portal's `/healthz` endpoint checks that the portal process is responding;
it does not verify playback. You can run the stack check against a running
installation:

```sh
docker compose --profile test run --rm stack-check
```

This checks internal endpoint reachability, not provider authorization, stream
availability, or successful playback. Optional services disabled via
`AIO_ANIME_REPLICAS=0` or `AIO_TUNNEL_REPLICAS=0` are expected to be unavailable.

If setup appears stuck, check the portal and controller logs, verify that the
Docker Engine is running, and confirm the configured replica flags and required host
ports. If a manifest URL fails remotely, verify that its public base URL,
DNS/TLS ingress, and selected service endpoints match the addresses clients can
reach.

Automatic Prowlarr setup skips indexers whose schema has blank username or
password fields. Configure those credentials in Prowlarr before enabling the
indexer. Indexer or proxy validation failures are separate from service startup
readiness.
