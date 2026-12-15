# Updating an existing LXC install to `redesign/portal-shell`

For a stack already installed in a Proxmox LXC from the older branches.
For fresh installs, use [LXC guided setup](LXC-GUIDED-SETUP.md) instead.

What changes in this update, in brief:

- Redesigned 8-page portal (Home, Streaming, Catalog & playback, Extras,
  Access & Network, Services & Health, People, Tools) with hardened auth.
- StremThru replaced by AIOStreams' native Library preset; SubSense
  replaced by BttrSubs; the Bento preset is removed. On the next portal
  apply, saved profiles have retired presets (`stremthruTorz`,
  `stremthruStore`, `subsense-local`, `bento-anime`) stripped automatically.
- Posters+ is replaced by Pictorium (dynamic poster generator, host
  port 8090 by default via `PORT_PICTORIUM`). No action needed: the
  portal apply rewires AIOMetadata's poster provider to Pictorium.
  The old `data/postersplus` directory is no longer used and can be
  deleted.
- Local Jikan now runs with Redis + Typesense sidecars and a patched
  image (worker-leak fix baked in); full-text anime search works for
  titles present in the local catalog.
- AIOStreams pinned to v2.39.0.

## 1. Enter the LXC and preserve local edits

```sh
pct enter <lxc-id>            # or ssh into the container
cd <stack-checkout>
git status                    # expect a dirty README.md on old installs
```

A dirty `README.md` blocks `git pull`. Stash local edits first (the
deploy `.env` is gitignored and is **not** touched by stashing):

```sh
git stash push -m pre-redesign-update
```

## 2. Switch to the redesign branch

```sh
git fetch origin
git checkout redesign/portal-shell
git stash pop                 # resolve any README.md conflict in favour of your edits
git diff                      # review what came back
```

## 3. Check the LXC's own `.env` (do not copy another machine's)

Keep this LXC's own values. In particular:

- `ADDON_PASSWORD` — your existing strong password (12+ characters).
- Cloudflare credentials — this LXC's own tunnel token/credentials.
  Never copy tunnel credentials or secrets from a different install.
- Provider keys (TMDB, MDBList, debrid, Usenet/indexers) as before.

New generated secrets are created automatically on first apply when
missing (`JIKAN_TYPESENSE_API_KEY`, `BTTRSUBS_CONFIG_SECRET`) and
preserved once set. (The Jikan response cache now lives on the shared
Redis, DB 0 — hardcoded upstream, so no separate Jikan Redis or
password.)

## 4. BttrSubs subtitle configuration (auto-wired)

On stack apply, `setup_stack.py` automatically configures **BttrSubs** via
`/configure` when `BTTRSUBS_MANIFEST_URL` is unset (using `ADDON_PASSWORD` and
any configured `OPENSUBTITLES_API_KEY`, `SUBDL_API_KEY`, `SUBSOURCE_API_KEY`,
or `WYZIE_API_KEY`), saves `BTTRSUBS_MANIFEST_URL` to `.env`, and wires it
into AIOStreams.

If you want to customize BttrSubs manually or create per-person subtitle
configs:

1. Open `http://<lxc-host>:7000/configure` and sign in with
   `ADDON_PASSWORD`.
2. Connect AIOStreams: address `http://aiostreams:3000`, UUID from
   `data/aiostreams/aiostreams_install.json`, password `ADDON_PASSWORD`.
3. Enter your subtitle keys, choose languages, and create the configuration.
4. Copy the install URL into `BTTRSUBS_MANIFEST_URL` in `.env`. Treat it like a
   password: it embeds your encrypted configuration.

## 5. Build, pull, and start

```sh
docker compose build          # controller + locally built jikan-api (patched image)
docker compose pull           # aiostreams v2.39.0 and other pinned images
docker compose up -d
```

Notes:

- `jikan-typesense` starts with the anime profile and creates its own
  `data/` volume (the Jikan cache uses the shared Redis, DB 0). Do not
  add a `pids_limit` to `jikan-typesense`: version 0.24.1 crash-loops
  under a PID cap.
- `pictorium` replaces the old `postersplus` service (host port
  `PORT_PICTORIUM`, default 8090). If 8090 is already taken on this
  host, set `PORT_PICTORIUM` in `.env` before `docker compose up`.
- First Jikan start seeds genres/producers automatically. The full
  catalog crawl is manual and optional (hours, MAL rate-limited):

  ```sh
  docker exec -d <jikan-api-container> sh -c \
    'php artisan indexer:anime --delay=1 >> /tmp/indexer-anime.log 2>&1'
  ```

Existing DockTun installs were placed on host port 8081 and keep
that port when the installer re-runs (it preserves the detected
port). To move DockTun to 8080 instead: in
`/opt/docktun/docker-compose.yml` replace the three `8081` literals
(the `ports:` mapping, the `PORT=8081` environment, and zeroconf
`DOCKTUN_PORT=8081`) with `8080`, then recreate with
`docker compose up -d` in that directory. Only do this if Wolf Den
does not also run in this LXC — Wolf Den defaults to 8080 as well,
and both cannot bind it; leave DockTun on 8081 in that case.

## 6. Re-apply and verify

1. Open the portal and apply the stack (Home → apply / "Connect my
   stack"). Watch for BttrSubs and Library coming online, and retired
   presets being stripped.
2. In Stremio, confirm the manifest still loads and the catalog count
   looks right (~90 with anime replicas on).
3. Run the portal playback test, and open a title with subtitles to
   confirm BttrSubs entries appear.
4. Spot-check anime search in Stremio/Jellyfin if you use the anime
   catalogs.

## 7. Roll back

```sh
git checkout docs/portal-redesign   # previous branch
docker compose up -d --build
docker compose stop jikan-redis jikan-typesense bttrsubs pictorium   # optional
```

Then re-apply in the portal. Note that applying under the old code
will strip the BttrSubs preset again, so re-apply once more after any
future return to `redesign/portal-shell`.
