# Operations, backups, and troubleshooting

## Keep credentials and admin access safe

- Keep the setup portal on a trusted network. Port `8088` is an administrative
  surface; do not route public player traffic to it.
- Keep provider credentials and generated secrets in `.env` or the portal.
  Never commit `.env`, `data/`, or backup archives.
- The portal and controller mount the host Docker socket. Treat their access as
  Docker Engine administrator access.
- Internal service ports bind to loopback by default. Changing
  `INTERNAL_BIND_IP` to `0.0.0.0` makes those ports reachable on all host
  interfaces; apply firewall rules before doing so.
- AIOStreams uses `SECRET_KEY` to encrypt saved configurations. Setup generates
  one for a fresh install and preserves the existing value when AIOStreams data
  is present. Keep the key with your backups; changing or losing it can make
  saved configurations undecryptable. Restore the original key rather than
  generating a replacement.

## Backups and restore

The portal's **Maintenance** section can create, download, list, prune, and
restore stack backups. The default automated schedule is daily and the normal
rotation keeps five archives. Backups are stored under `backups/` in a source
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
