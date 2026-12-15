# Changelog

All notable changes to AIOStreams-All-Local, newest first.

> How this file was derived: generated 2026-12-15 from the actual git
> history on `origin/main` (tip `564fe22`, the PR #32 merge), after
> `git fetch origin --tags`. It covers 642 commits dated 2026-10-27 to
> 2026-12-15 and every release tag: app tags `v1.0.0` to `v1.7.0`,
> Proxmox LXC tags `proxmox-lxc-v1.1.1` to `proxmox-lxc-v1.4.2`, plus the
> non-release marker tag `backup-pre-claude-2026-12-08`. Entries are
> summarised per release with the notable commits named by short hash;
> merge-only and test-only churn is folded into the release it shipped
> with rather than listed commit by commit. Commit counts per section
> count every commit in that range, merges included.

Tag index: `v1.0.0` (2026-11-01), `v1.1.0` (2026-11-01), `v1.2.0`
(2026-11-02), `v1.3.0` (2026-11-15), `v1.4.0` (2026-11-16),
`v1.5.0` (2026-11-16), `v1.6.0` (2026-11-16), `v1.7.0` (2026-12-03),
`proxmox-lxc-v1.1.1` to `proxmox-lxc-v1.4.1` (2026-12-06),
`proxmox-lxc-v1.4.2` (2026-12-07).

---

## Unreleased

Everything after `proxmox-lxc-v1.4.2` (2026-12-07) up to `origin/main`
`564fe22` (2026-12-15) — 263 commits. Headline: PR #32
(`redesign/portal-shell`, merge commit `564fe22`) lands the portal
redesign, the Yomi-based `anime-meta` addon, and a round of
security hardening. There is no app version tag for this work yet.

### Migrations and breaking changes (read first)

- **Saved anime preset URL port changed inside the stack** (`b520cc8`):
  the standalone `anime-meta` Compose service is deleted and the
  `jikan-api` service now pulls `ghcr.io/ooflyeyesoo/yomi-api:latest`
  with no build step. One Yomi listener on container port 8080 serves
  the Jikan `/v4` API plus the addon routes (`/manifest.json`,
  `/catalog/*`, `/meta/*`). Internal addon URLs therefore change from
  `http://anime-meta:7006/manifest.json` to
  `http://anime-meta:8080/manifest.json` (setup preset, portal
  targets, probes and benchmarks updated). Host-side links are
  unchanged: host ports 8001 (`PORT_JIKAN_API`) and 7006
  (`PORT_ANIME_META`) both map to container 8080, and `jikan-api`
  carries the `anime-meta` network alias.
- **`anime-kitsu` removed** (`3db99de`, cleanup `16e70d9`): the
  standalone anime-kitsu service, its build tree and its
  preset/template entries are deleted; its catalogs (trending,
  upcoming, OVA, specials) are now served by `anime-meta` from local
  snapshots refreshed nightly in-process. Leftover CI references were
  pruned the next day (`16e70d9`).
- **Compose profiles removed** (PR #25, `b86de61`; `214c4de`,
  `e382b61`, `ed001ed`): user-facing Compose profiles are gone and
  optional services are gated by replica counts instead. A shared
  migration derives replicas from the old profile setting and the
  migration is preserved across portal saves and LXC re-runs, but
  anyone scripting `docker compose --profile ...` must switch to the
  replica/`AIO_*_REPLICAS` style.
- **Portal no longer holds the Docker socket** (`c31a01c`, `dfd4326`):
  all portal Docker access is routed through the controller; the
  socket mount is removed from the portal service. Upgrades that
  reuse an old generated Compose file need a re-apply so the mount
  disappears.
- **Service swaps users may notice:** StremThru replaced by
  AIOStreams' native Library preset (`e820130`), SubSense replaced by
  the BttrSubs subtitle addon (`d48fe77`), Posters+ replaced by the
  Pictorium poster provider (`e8156aa`), Byparr replaced by Solverr
  and then by Reclassified FlareSolverr (`43c4edf`, `6694b5d`), and
  the Bento preset plus the `STREMTHRU_AUTH` secret cluster deleted
  (`eb0f26f`, `b55fa04`).
- **Postgres trust auth removed** (`0f97536`) and literal credential
  fallbacks fail closed (`b3835c8`): installs relying on passwordless
  local Postgres access or on built-in fallback credentials will now
  stop instead of falling back.
- **Proxmox LXC secret generation pruned** (`16e70d9`): fresh
  Proxmox installs no longer generate the Jikan Mongo/Typesense-era
  secrets `JIKAN_TYPESENSE_API_KEY` and `JIKAN_REDIS_PASSWORD` (now
  6 generated secrets, down from 8; `scripts/proxmox-lxc.sh.sha256`
  regenerated). Existing installs keep working — the old values are
  simply unused.

### Portal and UI

- Eight-page shell replaces the old Setup-page layout: no Setup page
  and no quick-settings hub (`013d386`); the quick-settings hub is
  later dissolved entirely and per-service quick settings are exposed
  on the service cards instead (`ef0acca`, `71d01d4`).
- New "People" area: AIOStreams child configs per person with short
  username aliases and short jellyfin/stremio-free profile links
  (`0f78bac`, `53394fc`), per-person AIOMetadata profiles with
  rotation repair (`fea1849` and the `825c077`..`d9d26d0` repair
  series), and a shortened shared-profile empty state (`78497ef`).
- Visual identity: ops-professional terminal tokens and chrome
  (`be3c435`, `6a6150b`), per-browser themes (System/Dark/Light/
  Ocean/Ember, `545ef6a`), multi-theme contrast and focus-ring polish
  (`6ebf706`), light-theme contrast fixes (`2d687f6`), and an
  accessibility pass over semantic HTML, landmarks, headings, labels
  and dialogs (`6449df9`, `fc0f282`).
- Home becomes a guide rail: a live path to playing (`2938649`, with
  auto-collapse in `afb6405`), an AIOStreams engine status card
  (`46f3f61`), and a Stats HUD that reads the real player video
  element (`9877549`), replacing the earlier fake HUD (`5043c68`).
- Services page: request-flow status strip above the grid
  (`cd46b17`), setup-state dots on cards (`fb20ccf`), cross-service
  log alerts digest (`4feb259`), AIOStreams update line on its card
  (`a45e21d`), per-browser card fold memory (`a42f9d4`), and
  mockup-9 infra cards with per-card resources and section tabs
  (`98d949e`).
- Backup centre grows up while the redesign lands: labelled archives,
  keep-7 retention, restore preflight and an activity journal
  (`6eda805`); the activity journal moves to top level (`41515c1`).
- Secret masking in the UI (`29b6d76`), profile credentials masked in
  access logs (`154e68e`), NZB key
  masking and saved-key recognition (`ef0acca`, `a7207ed`), and
  strict CSP with Secure cookies over https (`a6956fb`).
- Dead Search Broker UI, endpoint and module retired (`21ef953`);
  dead HTML ids, routes, helpers, CSS and imports swept out in a
  series of cleanup commits (`e07310f`, `9b49e3a`, `abb8703`,
  `57a35ed`, `fec68ef`, `7a5e150`).

### Anime, Yomi and metadata

- In-repo Yomi first: the PHP Jikan/Mongo/Typesense sidecars are
  replaced by lean Yomi (Node/SQLite) (`2433008`); a Jikan
  Redis+Typesense search sidecar experiment follows (`9dd3a24`), then
  Jikan moves to shared-redis cache and the `jikan-redis` sidecar is
  dropped (`3c19f34`); the Jikan build becomes a slim Alpine build
  from pinned upstream source (`add8a05`).
- `anime-meta` is built in-repo as an internal Yomi catalog/meta
  addon with anime-kitsu parity (`aff67c6`), then gains AniDB
  resolution via Yuna relations plus AniList catalogs (`70541c2`).
- ID crosswalk: a local Fribb crosswalk (34k entries) becomes the
  primary resolver (`34f3c99`), Otaku-Mappings gap-fill is merged in
  and `meta.imdb_id` is exposed (`943a5e0`), a hand-edits overlay is
  added (`7242321`), and LumiereDB provides IMDb gap-fill
  (`5b17b7e`).
- anime-kitsu is absorbed into anime-meta with a nightly dataset
  refresh (`3db99de`: AniBridge TMDB bridge for per-video IMDb
  fields, nightly Fribb+Otaku crosswalk merge, Kitsu catalog
  snapshots into the data volume).
- Final form at the tip: `anime-meta` served from the pulled Yomi
  image, packaged/manager images drop the in-repo jikan-api and
  anime-meta builds (five packaged images remain), and the orphaned
  `ANIME_META_MEM_LIMIT` control is repurposed as
  `JIKAN_API_MEM_LIMIT` (`b520cc8`). The packaged portal image also
  gains the docker CLI and Compose plugin in the same commit, fixing
  live backup/restore there.
- AIOMetadata card is demoted and local Jikan wired for real, with
  Posters+ decoupled (`ac9936a`); AIOMetadata image bumped
  4.2.3 to 4.3.1 (`1e37fb5`).

### Services and stack

- AIOStreams pin bumped v2.38.1 to v2.39.0 to v2.39.1 (`90427d9`,
  `3d7f3ea`); Redis image 7-alpine to 8-alpine (`77ce5d0`).
- Slimming: portal/controller images shrunk by a combined 424 MB
  (`8e9256d`), BttrSubs rebased on a slim custom ffmpeg (-365 MB,
  `420e95e`), Reclassified FlareSolverr replaces the much larger
  Solverr image (`6694b5d`).
- The one-shot `init-postgres` service is removed and the unused
  `aio` superuser creation dropped from init SQL (`3a2cfba`,
  `58e9e1d`); `usenet_backbones` data is shipped in controller and
  bootstrap images (`191104b`).
- Indexers and Usenet: backbone-aware backup-server warnings
  (`665c96a`), Roadie grab teaches that busy NNTP servers are not
  credential rejections (`938cab9`), indexer keys are proven with a
  tiny search with daily quotas reported (`5b10216`), and Prowlarr
  gains Roadie tier tags `aio-main`/`aio-fallback` with sequential
  fallback groups (`8b791fb`).
- Service tuning becomes user-facing: bounded per-service tuning
  options with hardened error redaction (`c890b74`),
  per-service memory-limit options (`1dd5308`, `e631bfc`), dead
  `SEARCH_*` env vars removed (`546b2fd`), and
  `STREMTHRU_FEATURE` set so heavy sync workers stay disabled
  (`c5621c6`).
- Installer/portal wiring fixes around the swaps: BttrSubs
  auto-configure verified (`3152f53`), Pictorium accepted as a healthy
  poster provider (`c62eff9`), CF indexer wiring fixed (`43c4edf`),
  and AIOStreams' published port bound to `INTERNAL_BIND_IP`
  (`878886f`).

### Security and hardening

- Portal auth fails closed, templates are gated, and the secret
  bundle is POST-only (`5403549`); version/manifest-ready endpoints
  are gated at their handlers (`2b7c738`, `154e68e`).
- Every in-container Docker call is funnelled through the
  controller's allowlist and the portal socket mount is removed
  (`c31a01c`, `dfd4326`); the controller later gains exact-shape exec
  validation and project scoping (`08ab336`).
- Postgres trust auth dropped (`0f97536`); all `:latest` images
  pinned to version tags or digests, and own images version-tagged on
  release (`4a30b3d`); literal credential fallbacks removed so
  misconfiguration fails closed (`b3835c8`).
- Backup safety fixes land as PR #16 (`a499e41`) within a broader
  hardening wave covering bootstrap, watchdog, SSRF validation,
  portal auth, proxy isolation, LXC provisioning, Compose defaults
  and GitHub workflows (`c37f5b9`, `72f6c63`, `cf5da00`, `5188ea5`).
- Secret values are escaped correctly when written by the LXC and
  env-preparation code, with LF line endings enforced for checksum
  sidecars (`72f4c7b`, `55901ae`); portal password policy tightened
  as part of the socket-removal commit (`dfd4326`).
- Defence-in-depth sweeps continue to the tip: setup/LXC bash
  hardening (`ba7da66`), portal routing/validation refactor with
  secret masking (`7e45a22`), tools edge-case hardening with new unit
  tests (`e279864`), and a final security-audit remediation pass
  (`c3acc8c`, `af09663`).

### Proxmox LXC installer (post-v1.4.2 fixes)

- Private guided credential entry added to the installer
  (`08819b1`, merged via `57cbca4`).
- Wizard follow-up fixes (PR #14, `245f0cf`): indexer URL hosts,
  storage/bridge prompts, guided keys appending, locale warnings,
  UFW first-enable failure, failed-unit diagnostics and the wizard
  repo prompt (`0f24dea`, `2d133de`).
- Updating an existing LXC is now prompted for, and imported env keys
  are applied through stack-bootstrap (`caacddc`); storage/bridge
  choices are preserved on re-provision and UFW is reloaded after
  Docker rules are injected (`48dc753`, `ef1d652`).
- Optional local console password prompt for root and the admin user
  (`f0232d4`); DockTun default port changed to 8080 (`c6af60c`);
  `--help` URLs pinned to the script version (`8cd9548`).
- Runbooks added for moving an existing LXC to the redesign branch
  and for the Pictorium swap / DockTun port change (`3fcf396`,
  `02191ed`).

### CI and release

- Dependabot fixes and base-image bumps throughout: root entry moves
  to the `docker-compose` ecosystem (`4f7821b`), Node 22 to 26 and
  Python 3.11/3.15-alpine bumps, GitHub Actions pins raised
  (`602b3c9`..`4a5c6c1`). The marker tag `backup-pre-claude-2026-12-08`
  points at `4a5c6c1`.
- The PR #32 merge needed a short CI fix-up series on 2026-12-15:
  anime-meta added to the portal's internal service targets
  (`e3514a1`), leftover anime-kitsu/jikan sidecar references pruned
  from merged main (`16e70d9`), the acceptance fixture seed made to
  work with the unprivileged portal (`57a2a47`), and the backup live
  check run as root so it can open the Docker socket (`013c884`).
- Test coverage expands with the redesign: route/bundle parity,
  memory-limit UI, engine-status, transport allowlist, activity and
  backbone tests (`f35bc66`, `e631bfc`, `d103397` merges).

---

## proxmox-lxc-v1.4.2 — 2026-12-07

13 commits since `proxmox-lxc-v1.4.1`. Tagged release of the Proxmox
LXC creation script; the annotated tag carries the full fix list and
the one-line installer URL.

- Indexers file now applies on re-runs (Compose `ps --all`, valid
  flag, quote/comment stripping when reading Usenet settings);
  staging file cleaned up on abort; env-init no longer drops
  `AIO_DOMAIN` / `AIO_PROFILES` (`1844bfd`, merge `07a1ad0`).
- Re-push preserves the AIOMetadata manifest, the portal loads a
  fresh env file on re-push, and the usenet-only template survives a
  page reload (`0922080`, `1471c0a`).
- CI must never cancel an in-flight manager-images run (`0b3807a`);
  repush tests isolated so Docker test runs are hermetic (`d8ce110`).
- Example-config comment fixes and `PIPELINE_CACHE_TTL` fallback
  aligned to 1800 (`ff20140`, `71984af`, `01efc9d`).
- Installer re-pinned to v1.4.2 (`52a56fc`).

## proxmox-lxc-v1.4.1 — 2026-12-06

3 commits since `proxmox-lxc-v1.4.0` (`ae2578d`, merge `22fd552`,
checksum commit `aa58e0b`).

- Installer checksum verification is now done by the installer
  itself with `sha256sum` before anything downloaded is executed; a
  mismatch refuses to run.
- Generated backup job hardened: `umask 077`, private directory,
  archive written to a `0600` temp file and atomically renamed.
- Directory values validated and safely quoted where they are
  interpolated into generated scripts and systemd units.
- **Migration:** whole-container `vzdump` backups removed
  (`--vzdump-daily` / `--vzdump-storage` and the wizard prompt are
  gone); recovery is rebuilding from the keys/indexers files, with
  the in-LXC `aio-backup` tarball as the wizard's backup prompt
  (default off).
- Watchdog restarts only containers in the intended Compose project
  carrying an approved label, failing closed otherwise.
- Wizard gains OS template / CPU / memory / root-disk prompts, with
  an inline warning below 8192 MiB RAM.

## proxmox-lxc-v1.4.0 — 2026-12-06

5 commits since `proxmox-lxc-v1.3.0`.

- Interactive install wizard for the LXC script (`ba62746`, merge
  `2dfed88`).
- Bootstrap fix that also rides this tag: a missing TMDB/Fanart key
  degrades optional metadata instead of failing the whole bootstrap
  (`f8effec`, merge `d55db71`).

## proxmox-lxc-v1.3.0 — 2026-12-06

3 commits since `proxmox-lxc-v1.2.0` (`2cb2c39`, merge `989be8c`,
checksum commit `cd4b088`).

- Bulk indexers and Usenet servers can be supplied from a file.

## proxmox-lxc-v1.2.0 — 2026-12-06

3 commits since `proxmox-lxc-v1.1.1` (`cf8cbff`, merge `23e0ccd`,
checksum commit `1f8d428`).

- Fully-automatic LXC run mode: auto-start by default, GPU driver
  degrades gracefully, and `--aio-env-file` support.

## proxmox-lxc-v1.1.1 — 2026-12-06

69 commits since `v1.7.0` (2026-12-03 to 2026-12-06). This window
contains the December cleanup merges that created the LXC installer
and reorganised the portal, so the LXC entries and the portal entries
below are the same body of work seen from two sides.

### Proxmox LXC installer created

- Proxmox LXC creation script added (adapted from DockTun, with
  fixes), then P1+P2 hardening: backups, snapshot-before-destroy,
  watchdog unit, `--config`, `--docker-data-dir`, `--aio-up`,
  versioned releases and `--aio-profiles` (`1ff798b`, `486ccd3`).
- Pre-run checks and v1.1.0 additions: host preflight, GPU
  auto-detect, smoke test, driver match, `vzdump` hooks, disk watch
  and self-update (`470e029`, merge `3db8899`). Note the `vzdump`
  path is removed again in v1.4.1 above.
- Sizing defaults: 8192 MiB RAM and 64 GiB disk, warning below
  8192 MiB (`b27172f`).
- One-line installer (`v1.1.1`) and the script's home moves into this
  repository (`a9fc1e8`, merge `28c3e2a`, checksum `f65e567`).

### Portal and backend cleanup (same window)

- Portal reorganisation steps 1-7: guard tests for the page system,
  then Setup becomes a one-step-visible wizard, the Overview hero
  becomes a status checklist card, Diagnostics/Tools alignment, and
  unified nav labels with a Users page header (`95f5b97`..`4acb7a9`,
  merge `03ba364`).
- Tier 1-4 feature batches: config re-push, base-profile picker,
  version display (`b1e0dc4`); playback controls — auto-remove,
  preload, autoplay (AYST), limits, preferred resolution
  (`288757d`); show-all-keys toggle and Test Saved Key providers
  (`f799183`); Live TV (M3U/Xtream presets), PAR2 rebuild and
  precache failover (`8200f0e`).
- Health consolidation: watchdog probes derive from the service
  inventory; reachability/trace/stack-check probes unified on one
  probe table (`cc312e9`, `10d6525`).
- Silent-failure fixes: swallowed failures surfaced, env-file
  parsing unified in a shared helper (`01777e3`, `c9820ee`), and
  importing the setup stack no longer writes the env file
  (`3f3e41a`).
- Held items: exit code 2 on partial runs, explicit probe status,
  restart-failure alerts (`775fc8d`); version/status caches no
  longer read as fresh on freshly booted hosts (`fbb5b8a`, `911640a`).
- Open-issues fixes: TVDB Test Saved Key, anime checkbox effective
  state, mobile nav Users/Tools entries (`f0f0ff7`).
- Setup script fixes from PR #7 and the first cleanup steps
  (`ad0ee9a`, `294af95`..`36e198a`).
- Anime support section redesigned with a unified Overview and Setup
  toggle, with a follow-up clarifying how to apply anime profile
  changes (`6566362`, `f4ea88f`).
- Metadata fallback, scoped restarts and preserving setup updates
  fixed (`0d0206a`); AIOMetadata TVDB lookups fall back when the key
  is unset and jikan-api/portal memory is capped (`3734143`); the
  unused Jellyfin Quick Connect Pair button and toolbar are removed
  (`afe02ae`).

---

## v1.7.0 — 2026-12-03

152 commits since `v1.6.0` (2026-11-16 to 2026-12-03). The annotated
tag summarises it as: per-section Portal UX and visual overhaul,
Stack Tuning and single-service restarts in Setup, saved API key
placeholders, Jellyfin pairing guide, Services role badges/filters,
Player Users search/badges, Diagnostics copy summary and resource
thresholds, and structured Maintenance/Config cards.

### Portal and UI

- 2026-12-03 polish wave merged at the tag: Overview readiness,
  Addon Hub, Quick Settings and playback verification UI (`3cd4d40`);
  Setup QoL with saved-secret badges, dirty indicator and Zilean
  tuning controls (`e08f108`); Services fleet cards with filters,
  role badges and restart actions (`5a9ccc9`); Users cards with
  pairing guide, filter and inline copy feedback (`9bb8bec`); Tools
  QoL — maintenance sub-cards, index controls, danger framing and
  config portability cards (`d099e0b`); Diagnostics telemetry,
  Zilean card and troubleshooting UX (`3ee1eb8`).
- Stack Tuning panel with single-service restart controls added to
  Settings during the window (`a24e1c5`, `324eb2d`); saved API key
  placeholders shown and the Jellyfin Pair button fixed (`0d5ea39`).
- Portal navigation and accounts streamlined while preserving LAN
  access (`34603c4`); Setup refined with Usenet priorities and player
  access verification (`c6054c1`); remote setup simplified and
  appliance cache/Byparr routing repaired (`b98c2b4`).
- LumiereDB gets a service card with rebuild action, database stats
  modal, live index metrics and rebuild progress (`56483cd`,
  `8aef371`, sandbox in `5f7f962`); the addon hub is elevated to a
  hero panel and the Bitmagnet/Jikan anime-db profile integrated
  (`4ccbd45`) — Bitmagnet is removed again later in this same
  window (below).

### Anime and search

- LumiereDB search integrated into AIOMetadata and a self-hosted
  Jikan API supported (`c5309a4`); the Tenrai Jikan endpoint becomes
  the default with a self-hosting override (`56483cd`, `79756af`).
- Direct Bitmagnet and RemuxDB probes wired into AIOStreams
  (`ab4ec68`), Bitmagnet database initialise/healthcheck fixes
  (`a7b85a8`), then Bitmagnet is fully decommissioned: service,
  volumes, provisioning, bootstrap, portal UI, doctor and tests all
  removed (`51b4c87`, `ba6d32e`), and autonomous Bitmagnet DHT crawling stopped
  (`402dc29`).
- Bento unified anime preset provisioned, Prowlarr anime indexers
  added and Comet purged from the preset (`330b66e`); anime source
  guard fixed with anirena/bakabt provisioned and the anime-only
  template completed (`5e6e532`); independent anime scrapers
  auto-enabled in bootstrap (`198742d`).
- Zilean work dominates late November: scraping decoupled from
  searches with a portal UI control (`21bf568`), benchmark-backed
  GC/batch-size/Lucene defaults (`d833a90`, `3bc1358`, `f1cd6ed`),
  disk-backed ingestion verified during native playback (`c4bc0c0`),
  and batch5000 adopted for low-load ingestion with a recorded CPU
  matrix (`3723f00`).

### Services and stack

- Usenet rework: NZB indexers move to direct Newznab presets with
  Prowlarr dedicated to torrents (`56a78c8`, `d188b90`); individual
  indexer testing with custom URLs and saved extra indexers
  (`7750a10`, `9cdecb0`); Usenet prioritised in streams while
  profiles streamline to core/anime and InfiniDysk is purged from CI
  (`a52a3f6`); Usenet limits, saved profile exports and proxy
  authorisation fixed (`c9537fe`).
- Remote access: single-domain Cloudflare Tunnel exposure for the web
  player (`f96c1c1`), remote-access guide with reverse-proxy snippet
  generator (`d9ec75d`, `074054b`), zero-token CNAME card and direct
  zone-id routing (`ff31580`), tunnel lifecycle/token persistence
  fixes for 502s (`10773d5`, `4489f66`, `02f99ca`), and reachability
  grouped with a `BASE_URL` sync (`b860505`, `27e54a3`); the tunnel
  origin target corrected to :3001 with reachability tests
  (`6078ac2`).
- Health and resilience: missing healthchecks added for
  bitmagnet/jikan and later services with API-key passthrough and
  Jikan rate limiting (`e04c7fa`, `4e041a2`); healthchecks restored
  after a round of removals (`d5e184a`); Prowlarr white page and
  InfiniDysk SPA routing fixed, Postgres limits set (`79f5403`);
  defensive error handling, exception safety and timeouts across
  bootstrap and the portal server (`56634df`).
- Performance: Redis/FlareSolverr/Postgres tuning and ZFS I/O
  optimisation (`26dc88f`); deep-dive dead-code elimination and
  edge-case fixes (`1b5af52`); encrypted backups and phase-1 roadmap
  optimisations (`9fd9e58`); 24/7 load reduction and portal/compose
  hardening (`8509a8a`).

### Fixes worth knowing about

- PRs #1-#6 land in this window: settings roadmap (`a392249`,
  #1), whole-system benchmarks (`f2f83c6`, #2), README/docs refresh
  (`bc0aac7`, #3), safe Docker installation paths (`c383606`, #4),
  waiting for Prowlarr before starting AIOStreams (`0e07885`, #5),
  and preserving secrets for existing stack data (`e09bc9c`, #6).
- Appliance image pulls recovered and startup failures reported
  directly (`0867087`); installation acceptance and native browser
  playback checks added (`35c091d`, `1b798dc`); container host-port
  diagnostics and gateway resolution fixed (`2698d12`).

## v1.6.0 — 2026-11-16

7 commits since `v1.5.0`. Tagged as: Comet and Search-Broker
decommissioned, SlickSync removed, direct Prowlarr torrent
integration, anime-scoped Knaben, LumiereDB search index, and a
10-service lean stack.

- Comet and Search-Broker retired in favour of native Prowlarr and
  the anime Knaben indexer (`0cca732`).
- Essential indexer priorities tuned and a `lumiere-db` healthcheck
  added (`d3d33d7`); traces of Comet/SlickSync purged from portal
  and docs (`26f0443`).
- Fixes: distroless `lumiere-db` healthcheck, search-broker image
  target pruned, oversized portal bodies drained (`d6d2de3`); Knaben
  preset guarded against unconfigured debrid services (`798a02e`);
  image pre-fetching and startup retry added to the workflow to
  avoid transient registry rate limits (`ccc7526`).

## v1.5.0 — 2026-11-16

1 commit since `v1.4.0`: `f75afc0` removes SlickSync bloat and
streamlines the stack to 11 lean services. Tagged as: SlickSync
removed, 11-service stack, LumiereDB and direct local Zilean
optimisation.

## v1.4.0 — 2026-11-16

2 commits since `v1.3.0`: direct local Zilean integration with a
LumiereDB SQLite search index (`b0a8272`), then Zilean routed
exclusively through AIOStreams with duplicate scraping in Comet and
Prowlarr disabled (`89e8201`).

---

## v1.3.0 — 2026-11-15

116 commits since `v1.2.0` (2026-11-07 to 2026-11-15) — the largest
app release. Tagged as: modernised Portal UI/UX, design tokens,
navigation, Prowlarr/InfiniDysk proxy hardening.

### Portal and UI

- Guided experience: a 3-question guided portal with pre-build
  browser tests (`2164fa7`), a 3-step quick-start guide with an
  explicit required-vs-optional hierarchy (`61490d0`), and portal
  simplification with visible exports and service dropdowns
  (`37d9a84`).
- Design system: sleek dark theme with glass surfaces (`f995e42`),
  then design tokens, sticky navigation, quick actions and a toast
  stack (`d2b0ca5`); log-dialog animations, mobile typography and
  status transitions polished (`8656ac0`); portal readability
  improved and playback tests gated on startup readiness (`af2fbc1`).
- Player integration: AIOStreams Web Player and a Jellyfin endpoint
  integrated (`f4d3048`), AIOStreams made the bundled player with
  shared sign-in restored (`91ef3c2`), player and manifest controls
  placed above setup (`0a97264`), an embedded service-viewer iframe
  modal with web-player auto-login (`782548d`), and an internal
  service-proxy gateway so admin iframes need no exposed ports
  (`44d15fd`).
- Inline video preview, AniSkip tester, container log inspector and
  a FlareSolverr probe added to the portal (`991ca24`); setup logs
  auto-open with one-click service-card log links (`8f21cfc`);
  shortcuts to self-hosted service interfaces added (`a864843`).
- Watch tracking section, Gemini AI search input, Usenet indexer
  guidance and dynamic OAuth linking added (`fc9eadf`); anime
  template selection and JSON grab options exposed on the main page
  (`5988f19`).
- Password gate disabled by default for local setup, with the
  reverse-proxy origin check hardened (`8dbd06a`); unified master
  admin auth with iframe auto-login (`dfb052d`); Comet given a 20s
  scrape timeout, supported scrape deadlines and next-episode
  warming (`ac792da`, `8abd1f7`).

### Proxy hardening

- Multi-IP ban protections enforced and StremThru Store enabled
  (`af3077b`); proxy coverage extended to non-debrid HTTP streams
  (`7282320`).
- Prowlarr SPA routing and API auth fixed inside the iframe view
  (`f08629f`); `urlBase` set natively with full prefixed paths
  forwarded (`a925937`); proxy fallback kept for unconfigured
  Prowlarr (`bf31528`).
- InfiniDysk admin auto-provisioned and reconciled with the master
  password (`87e50da`); antibot proxy probe made resilient to both
  Byparr and FlareSolverr payloads (`09738c9`).

### Services and streaming paths

- AIOStreams upstream features activated with KnightCrawler/Torrentio
  scraper integration (`2faeaf6`), then KnightCrawler references
  removed and Torrentio/RemuxDB/DMM unified as selectable public
  database integrations (`5cc21a8`, portal options in `5c3e6d2`).
- Native AnimeSub+ sources and EasyNews NZB support added, then
  isolated behind a single EasyNews owner (`cff5b30`, `ce53a4e`,
  `1bfec7b`); optional MediaFusion and Usenet setup automated
  (`494102c`) before MediaFusion is retired outright (`32e47ca`).
- Anime pipeline pillars: Redis caching, Zilean DMM Torznab indexer
  and NekoBT (`f307dc9`); AniSkip auto-skip, subtitle clarity,
  simulcast webhook alerts and predictive precaching (`7f9e741`);
  backup retention pruning, a self-healing watchdog daemon and live
  portal health telemetry (`985320f`); Zilean CPU throttling, fast
  scraper timeouts, indexer health, a memory watchdog and web
  shortcuts (`226a2f3`); Stremio deep-link, backup scheduler, alert
  throttling and anime delta refresh (`b8541b7`).
- AIOMetadata: full anime catalog suite in the Tamtaro anime template
  (`1a7af86`), Fanart clearlogos, multi-shape Posters+ overlays,
  earliest air dates and a 15-cast limit (`3c25520`); setup allowed
  without optional Fanart credentials (`bf5a09a`).
- Big retirements: debrid-search retired in favour of
  stremthru-store (`1d6f2ce`), mediaflow retired (`b3be0a8`),
  MediaFusion retired (`32e47ca`), Sootio retired with Prowlarr DHT
  indexers expanded (`5f4b878`), FlareSolverr swapped for the modern
  Byparr Camoufox solver (`f89fcfe`).
- Usenet: a prominent Usenet-Only mode with templates and
  BuiltinProxy routing (`bcde06c`), separated from AIOMetadata
  catalog selection (`8e8ab1e`); the portal is simplified to support multiple
  Usenet sources (`6ea7474`).
- Profiles streamlined to core, scrapers and a full-feature Nuvio
  profile (`825c12e`); stream/pipeline caching enabled in AIOStreams
  (`1a8913c`); appliance declared on port 8088 with DockTun discovery
  labels and a one-command `docker run` quickstart (`ad80970`,
  `9e66a0e`).

### Security, reliability and CI

- API error masking, security headers, input fuzzing and ARIA
  landmarks (`97e94d7`); backup extraction hardened against TarSlip
  on Python 3.12+ (`864ab48`); telemetry table hardened against XSS
  (`c35354b`); startup failures summarised without forwarding logs
  or credentials (`9f4f2f3`).
- First-start authentication migration fixed and configuration
  access keys required (`e6f09a8`); release startup failures masked
  by automatic restarts rejected (`5fce852`).
- Reproducible releases: pinned recoverable releases with verified
  timed addon routing (`26afe90`, `769c04a`), packaged deployment
  restored (`5c0ab99`), clean-checkout CI mounts fixed and duplicate
  Compose definitions rejected (`2d234c6`), and a tested Compose
  bundle recorded (`f103f4e`, `e78b3ff`).
- CI/release-bundle diagnostics: step summary, ERR trap, annotation
  titles and always-uploaded artifacts (`6721712`, `2b518a9`);
  pre-push verification gate added and hardened (`ab4443a`,
  `5012956`); SQLite WAL snapshot, health-probe timeout and fixture
  caching fixes (`1a88489`, `077b786`).
- Maintenance fixes: backup, cleanup, update and OAuth defects
  tested and fixed early in the window (`5001bb7`); setup available
  when SubSense is unhealthy (`07ce628`); native addon configuration
  exposed in the portal (`1185f42`).

## v1.2.0 — 2026-11-02

1 commit since `v1.1.0`: `1f5eae5` reduces the stack memory footprint
by 50% (per the commit subject) and adds a live resource monitor and
a cache cleaner.

## v1.1.0 — 2026-11-01

1 commit since `v1.0.0`: `5016bcb` adds a fast stack backup/restore
utility, an auto-update command, a Cloudflare tunnel profile and
Trakt portal integration.

## v1.0.0 — 2026-11-01 (and the initial snapshot)

3 commits up to the tag, starting from the initial clean snapshot
`55c30f1` (2026-10-27):

- `55c30f1` — initial clean snapshot of AIO Local (2026-10-27).
- `5c27a2d` — stack hardened, scraper routing optimised, container
  healthchecks added, setup tools enhanced (2026-11-01).
- `a2e574d` — docker log rotation across services, Simkl and AniList
  support integrated (2026-11-01). Tagged as a unified 22-service
  self-hosted streaming backend.

---

## Coverage note

Section commit counts sum to the 642 commits on `origin/main` between
2026-10-27 and 2026-12-15: Unreleased 263, proxmox-lxc-v1.4.2 13,
v1.4.1 3, v1.4.0 5, v1.3.0 3, v1.2.0 3, v1.1.1 69 (the v1.7.0 to
proxmox-lxc-v1.1.1 window), v1.7.0 152, v1.6.0 7, v1.5.0 1, v1.4.0 2,
v1.3.0 116, v1.2.0 1, v1.1.0 1, and 3 commits up to and including
v1.0.0. History was fetched in full (`git fetch origin --tags`); no
shallow-clone gaps were hit, and every fetched tag is an ancestor of
`origin/main`. This file is generated from that history — regenerate
it from `git log origin/main` and `git tag` rather than editing
release facts by hand.
