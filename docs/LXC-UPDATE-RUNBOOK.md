# Updating an existing LXC install to `main`

For a stack already installed in a Proxmox LXC from the older branches.
For fresh installs, use [LXC guided setup](LXC-GUIDED-SETUP.md) instead.

## Quick update (current installs)

Inside the LXC, run:

```sh
update
```

(Or, from your stack checkout directory, `./setup.sh update`.)

It runs a fast-forward `git pull` when your working tree is clean, completes `.env` initialization, pulls and rebuilds Docker images, restarts the stack, and runs the post-update health check. Set `AIO_SKIP_GIT_PULL=1` if you only want to update container images.

For older branch migrations (or when `git status` shows local edits), follow the manual steps below.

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
- Optional Yomi serves the anime API and addon from one image and stores
  SQLite data in `./data/yomi`.
- AIOStreams pinned to v2.39.1.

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

## 2. Switch to `main`

```sh
git fetch origin
git checkout main
git pull --ff-only origin main
git stash pop                 # resolve any README.md conflict in favour of your edits
git diff                      # review what came back
```

## 3. Check the LXC's own `.env` (do not copy another machine's)

Keep this LXC's own values. In particular:

- `ADDON_PASSWORD` — your existing strong password (12+ characters).
- Cloudflare credentials — this LXC's own tunnel token/credentials.
  Never copy tunnel credentials or secrets from a different install.
- Provider keys (TMDB, MDBList, debrid, Usenet/indexers) as before.

First apply generates `BTTRSUBS_CONFIG_SECRET` if missing and preserves it
once set.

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
docker compose build          # locally built services
docker compose pull           # aiostreams v2.39.1 and other pinned images
docker compose up -d
```

Notes:

- With anime enabled, check Yomi inside the LXC with
  `curl -fsS http://127.0.0.1:8001/health` (default port).
- `pictorium` replaces the old `postersplus` service (host port
  `PORT_PICTORIUM`, default 8090). If 8090 is already taken on this
  host, set `PORT_PICTORIUM` in `.env` before `docker compose up`.

Fresh standalone installs run Compose in `/opt/aiostreams`. On an
existing LXC, use the original project directory to keep its data and
credentials. Do not start a second stack in the new directory.

From a trusted LAN client, check `http://<lxc-ip>:8088/` (Setup Portal)
and `http://<lxc-ip>:3001/api/v1/status` (AIOStreams). Keep companion
services on loopback. For local diagnostics, run
`./setup.sh status` in the project directory (or use the portal's **Services & Health** page).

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
git checkout <previous-commit-or-tag>
docker compose up -d --build
docker compose stop bttrsubs pictorium   # optional
```

Then re-apply in the portal. Note that applying under the old code
will strip the BttrSubs preset again, so re-apply once more after any
future return to `main`.
