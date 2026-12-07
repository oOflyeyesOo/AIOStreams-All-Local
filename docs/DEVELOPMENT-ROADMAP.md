# Polish roadmap — November 22, 2026

## Guided LXC setup — December 7, 2026

Priorities for this development slice (based on main `697c97e`):

1. Extend the existing detected-default wizard with optional grouped credential entry, without requiring a text editor. Preserve file imports, CLI overrides and unattended operation.
2. Keep key entry hidden and files private from creation; retain fast local backup/recovery. Verify downloaded installers in private staging before execution.
3. Test skipped fields, imported settings, credential round trips, file collisions, checksum rejection and installer argument forwarding with synthetic data.
4. Document the setup flow and follow-up Proxmox acceptance checks in [Guided LXC installation](LXC-GUIDED-SETUP.md).

Work remains on an isolated development branch until reviewed. Live Proxmox provisioning and authenticated playback require a disposable target; unit tests do not establish those outcomes.

Implemented: grouped hidden credential entry, primary NNTP defaults, private exclusive file creation for keys/templates/indexers, and private verified installer staging. Existing imports and noninteractive operation remain supported. Validation: 24 focused Linux tests passed (8 guided-entry, 5 download-wrapper, 11 existing installer/parity), both Bash syntax checks passed, and source/manager Compose configuration validated. No live credentials were used. The existing shared dotenv parser still limits quote/backslash formats; the wizard explicitly rejects unsupported values rather than corrupting them. Not merged or published.

## Deeper metadata and setup verification — December 4, 2026

- Confirmed AIOMetadata 3.7.0's compiled TVDB adapter logs an error on every missing-key lookup: 20 fixture calls returned 20 empty results, invoked the error logger 20 times, and made zero HTTP attempts. Consola coalesced these into seven rendered messages. The fixture used an isolated read-only container with networking disabled, real adapter/logger code, and stubbed dependencies; this is not a full-server soak test or a reproduction of the reported production log rate.
- Fixed remaining missing-key routes: explicitly disable implicit TVDB search/collection engines and select TMDB for omitted series providers. Verified all three shipped presets and sparse saved profiles.
- Preserve saved API keys when a template contains blank placeholders. Explicit replacement keys still override saved values.
- A disposable live check authenticated to TVDB in 1,134 ms and fetched one series metadata response in 100 ms. Credentials/token stayed in the short-lived process; no credential file or live installation was used.
- Completed the setup-wizard preservation item below: Bash and PowerShell now send only entered fields through stdin to the atomic environment writer, preserving unrelated settings, secrets and comments. Blank answers retain saved values.
- Added controller endpoint tests for allowed targets, busy-job rejection and invalid paths.

Validation: 481 Linux Python tests completed successfully (two skipped); Bash and PowerShell syntax checks, setup Compose validation, manager freshness and portal structure checks passed. The preceding 114 JavaScript tests and desktop/mobile browser checks remain applicable; no frontend changes were made in this follow-up. Production AIOMetadata log volume and end-to-end fallback metadata remain to be verified after deployment. Not merged or published.

## Integration audit — December 3, 2026

Reviewed Gemini/Copilot changes through `afe02ae` on `codex/integration-audit-20261203`.

Completed in this development slice:

- Scope a service-card restart to the selected service and the controller's own Compose project. Preserve busy/failure responses; applying saved environment settings is a separate operation and may recreate other changed services.
- Recover visible service cards when a status refresh replaces a card during a restart, and preserve active filters. Report configuration application as queued, not completed.
- Preserve effective TVDB keys from saved/template configuration when deciding catalog availability; treat whitespace-only keys as absent.
- Preserve dotenv credentials with export/whitespace/BOM syntax, reject ambiguous duplicate secrets, and refuse to initialize saved data without its configuration. Complete templates now create the missing `.env` file.
- Discover all JavaScript unit suites in the standard local and Compose gates, including Services and Diagnostics.

Validation: Linux Python suite ran 469 tests successfully (two skipped); after two additional restart failure-path regressions, all 162 targeted portal/controller tests passed (one platform skip). JavaScript suites passed 114/114. Desktop/mobile navigation and full-app Setup browser checks passed. Controller image build, manager freshness, portal structure (zero findings), inventory, and source/manager/appliance Compose configuration passed. Fixture tests do not establish live provider playback or a production appliance upgrade.

Next priorities:

1. Completed December 4: replace setup-wizard whole-file `.env` writes with a preserving merge, so advanced settings survive rerunning the wizard.
2. Show controller job completion/failure directly beside service operations; distinguish a queued restart from verified readiness.
3. Add semantic cron/timezone validation before applying Zilean scheduling changes.
4. Resume isolated NNTP article delivery and backup/priority failover tests; keep authenticated discovery separate from sustained playback results.

Not merged or published; live installation and provider credentials were not used in this audit.

## Setup usability and appliance cache repair — December 1, 2026

1. Replace the oversized remote-access tutorial with compact routing controls, keeping local setup equally accessible and preserving input IDs/state.
2. Recognize only the appliance's intentional data-root link for cache cleanup; retain traversal protection and show file/space totals even for partial failures.
3. Name Byparr accurately while retaining FlareSolverr-compatible API identifiers; audit and repair managed Prowlarr proxy routing tags without overwriting custom proxies.
4. Verify desktop/mobile routing, cache behavior and provisioning regressions before merge.

Implemented: compact remote form, accurate Byparr labels, cache file/space totals on partial failure, narrow appliance data-link support, and managed Prowlarr proxy/indexer routing tags. Custom challenge proxies and disabled indexers remain unchanged. Cache agent implemented and tested path safety; proxy agent identified the configuration gap before its usage limit, and the lead completed provisioning, UI and integration. Validation: 439 Linux Python tests completed successfully (two skipped), 80 UI tests passed, desktop/mobile routing checks, inventory, Compose generation/config and portal structural checks passed. No live indexer challenge was attempted; upstream site availability remains unverified. User approved merging this tested update on December 1, 2026.

## Appliance registry throttling recovery — November 30, 2026

The appliance image built, but inner image pulls failed with `toomanyrequests`; only portal/controller started and the DNS probe masked the root cause. Serialize image downloads, retry transient failures with bounded backoff, stop startup after exhausted pulls, and expose a failure marker to the smoke test. Verify retry exhaustion, permanent failures and successful recovery without publishing an unverified appliance. Validation: Linux regression suite ran 428 tests successfully (two skipped); shell syntax and workflow YAML passed. Serialized downloads and retry behavior are covered by injected registry errors. A fresh end-to-end appliance registry run remains required before publication. User approved merging these fixes on November 30. Parallel final review was unavailable due to the agent usage limit.

## Setup workspace, account priorities and user verification — November 30, 2026

1. Give Setup a section navigator and readable compact form, keeping all fields in
   one form and preserving dirty state, validation and local/remote controls.
2. Default Zilean to a total 1.0 CPU quota (not core affinity). Preserve explicit
   overrides, GC0 and batch5000. Existing stored limits require a deliberate edit.
3. Expose native Usenet priority on primary and extra servers, with same-priority
   load sharing and optional backup-only status. Preserve legacy saved backups.
4. Verify native invited-user sign-in, isolation, history permissions, PIN/link
   changes and revocation against a disposable stack; never use live accounts.

Completed on the development branch: redesigned Setup navigation, primary/extra Usenet priorities, and the 1.0 CPU default. Fixed shared-history changes leaving incompatible custom trackers attached. Verified real native guest sign-in, cross-profile and owner isolation, denial of portal/configuration access, history changes, PIN/session revocation, link replacement, removal, and persistence after restarting portal and AIOStreams. Invites remain player-only; per-user AIOStreams/AIOMetadata administrator roles are not provided.

Validation: 423 Python tests passed (two skipped), 79 UI tests passed, full-app desktop/mobile Setup checks passed, and source/manager/appliance Compose validation passed. The disposable native account fixture passed and was removed. Existing explicit CPU limits are preserved; changing an installed stack requires updating its override and recreating Zilean. No live provider accounts or user installation data were used. Merge to main approved by the user on November 30; the tested source is ready for publication. The independent final reviewer hit its usage limit; the lead completed the final diff and structural checks.

## Compact account management and focused tools — November 29, 2026

1. Replace stacked server/indexer forms with concise summaries and explicit editors;
   retain saved secrets, validation, primary/backup behavior and keyboard access.
2. Separate player-profile access from operator/admin permissions. Expose only
   upstream-supported capabilities; never turn an invitation into shared admin access.
3. Give Diagnostics and Tools dedicated headings and focused task views, with a
   compact persistent status strip and working deep links.
4. Verify desktop/mobile flows, account validation, profile access controls and
   current regression suites before any merge or release.

Status (November 30): compact primary/extra Usenet and NZB editors implemented,
including saved-secret indicators and automatic expansion for invalid fields.
Diagnostics and Tools now show task-specific views with preserved deep links.
Users offers explicit own/shared history with confirmation; default invitations
remain separate. Upstream player profiles do not provide dashboard administrator
roles or AIOMetadata admin ACLs, so cross-service admin delegation remains a
separate feature, not an invitation toggle. Native schema reference:
https://github.com/Viren070/AIOStreams/blob/89f03f6f/packages/core/src/db/schemas.ts
Validation: 421 Python tests (2 skipped), 78 UI tests, desktop/mobile task navigation,
manual preview account editor review, structural audit and three Compose configs.
No live account permissions or deployed settings changed. Not merged or published.

## LAN-first navigation and addresses — November 29, 2026

1. Separate Overview, Setup, Users, Services, Diagnostics and Tools without losing unsaved settings or deep links.
2. Correct bare LAN address defaults; offer explicit address repair without overwriting custom domains or ports. Local use requires no domain or tunnel.
3. Test desktop/mobile navigation and LAN/public address regressions.
4. Follow up with a streaming-capable single-port gateway and candidate-image promotion after release acceptance. The existing admin proxy must not carry video.

Current slice: focused navigation and explicit LAN address repair implemented on the
working branch. Validation: 420 Python tests (two skipped), 74 UI tests, desktop/mobile
navigation fixture, structural audit and source/manager/appliance Compose validation.
Navigation fixture: `docker compose -f compose.test.yml run --build --rm navigation-tests`.
This checks navigation with synthetic settings, not end-to-end provider playback.
Published-address detection cannot infer custom outer Docker mappings automatically;
keep explicit custom addresses. A shared streaming ingress and release promotion gates
remain follow-up work; no images or main-branch changes were published in this slice.

## Playback-safe Zilean maintenance — November 28, 2026

1. Separate explicit background-scraping control from the search-provider toggle,
   preserving legacy behavior when the new control is unset. Forward tuning
   overrides into the appliance without overwriting its saved settings with defaults.
2. Validate source/manager/appliance configuration and scrape/search combinations.
   Keep current GC, batch-size and scheduling defaults until measured.
3. Build a disposable, credential-free benchmark with pinned images and synthetic
   data. Separate idle search from ingestion; measure correctness, latency,
   resource use and throttling. Never import into the existing installation.
4. Compare one setting at a time, including GC mode and batch size. Verify the
   installed image implementation before relying on upstream-main behavior.
5. Follow with representative ingestion plus playback-stall measurements on healthy
   storage. Synthetic or idle-query results cannot establish server playback safety.
6. Consider upstream reuse of IMDb matching data across batches only after confirming
   repeated rebuilding in the deployed version and testing memory/correctness effects.

Status: independent pause controls, compatibility tests, and isolated query/import
comparisons completed. See [measured results and limitations](ZILEAN-TUNING.md).
Representative ingestion with concurrent video playback remains pending. No new
tuning defaults were selected by the initial comparison alone.

Focused follow-up: compare baseline against GC0/batch1000 with 250,000 synthetic
IMDb entries and 100 distinct incoming titles, using two reversed-order passes.
Require exact hash-to-IMDb matches and unchanged seed records. Keep this limited
to ingestion; do not rerun unrelated integration suites or change live settings.
Completed: four diverse-title cases passed exact matching, seed preservation and
concurrent search checks. Combined GC0/batch1000 reduced mean fixture import time
about 10% and sampled memory about 31%. Following the earlier approval, defaults became
GC0/batch1000; explicit overrides remain respected and the CPU quota is unchanged.
Next evidence gap: real release ambiguity, disk-backed ingestion and media playback.

November 29 focused test: disposable named-volume PostgreSQL and rate-limited
180-second generated video, played in the native AIOStreams UI before starting
the import. Compare baseline/combined settings with exact ingestion assertions,
ongoing media delivery, playback progress/stalls/dropped frames, and database I/O
counters. This is Docker Desktop storage, not a validation of the server's ZFS/NVMe.
Completed: both cases passed exact ingestion/search checks and native playback
with zero stalls/dropped frames. Import times were 26.71/23.73 seconds. See
ZILEAN-TUNING.md for fixture scope and remaining server/high-bitrate limitations.

Next focused comparison: batch1000 versus stock batch5000 with CPU quotas0.5/4,
GC0 fixed, 10,000 incoming hashes and 250,000 IMDb entries on disposable disk-backed
PostgreSQL. Hold processor hints and database limits constant; verify real quotas,
exact matches and CPU-time deltas. Do not extrapolate full-import durations from
this synthetic sample or change production defaults without reviewing results.
Completed: all four cases passed. At 0.5 CPU, batch5000 took54.00s versus98.35s;
at4 CPUs,19.63s versus32.13s. Stock batch5000 is the next low-load candidate;
Approved and implemented: batch5000, GC0, CPU quota0.5; explicit overrides preserved.
Follow-up1/2-CPU tests completed with the same10k workload:27.00s/21.57s,
all matching/search checks passed. Production CPU quota unchanged;1CPU is an
optional speed/load candidate, not a measured fan-noise or server-playback fix.

Baseline: a89e303. This roadmap describes acceptance work; older completed labels
and historical performance figures do not establish that this revision passes.

## First slice: trustworthy configuration and diagnostics

1. **Credential safety (P0):** bind saved NZB keys to the exact normalized API
   endpoint, reject mismatched saved IDs and URLs, and never forward credentials
   through redirects. Require capabilities XML rather than any HTTP 200 page.
   Verify wrong host, subdomain, path, port, scheme and redirect cases with tests.
2. **NNTP testing (P0):** preserve successful authentication results through socket
   cleanup. Test accepted credentials, rejected credentials and connection errors.
3. **Truthful diagnostics (P1):** remove fabricated Lumiere counts, snapshot dates
   and progress percentages. Escape untrusted responses and search input; allow
   only valid IMDb IDs in external links. Verify unknown and zero values.
4. **Clipboard and save UX (P1):** show success only after copying succeeds;
   prevent duplicate submissions and preserve edits made during pending saves.

## Second slice: predictable deployment

- Preserve optional anime/Jikan profiles in the generated manager definition.
  Align controller defaults and packaged portal settings with the selected profile.
- Test core, anime, legacy aliases and all-service deployments against the same
  service inventory; optional dependencies must not block core readiness.
- Promote stable image tags only after complete release acceptance, avoiding
  partial image sets when one matrix build or live check fails.
- Review portal authentication defaults, Docker-engine privileges, PostgreSQL
  trust authentication and superuser credentials with an explicit existing-data
  migration plan. Do not rotate credentials or change database roles blindly.

## Third slice: account setup and search quality

- Add explicit Easynews account detection/validation from supported saved server
  entries, preserving an intentional opt-out and separate web-access validation.
- Explain why anime addons are disabled and which account/provider enables them.
- Benchmark current Zilean/native Prowlarr/Torz paths using identical titles,
  cache conditions and result counts. Retired Comet timings are historical only.
- Verify next-episode warming, concurrent viewers and unavailable upstreams
  without duplicate work. Distinguish search success from video playback.

## Acceptance and release

- Run Python regression discovery, frontend logic tests, generated manager checks,
  inventory checks and source/manager/appliance Compose validation.
- Build affected packaged images locally where Docker is available. Run disposable
  integration checks with fixture data, including actual HTTP redirect behavior.
- Browser, paid-provider, remote tunnel and NAS playback checks remain separate
  gates; report skipped checks honestly.
- Obtain user approval before merging, pushing to main or publishing images.

## Team review

### Completed locally

- Saved NZB keys are bound to the selected API endpoint; redirects cannot forward
  them. Responses must contain Newznab capabilities XML.
- NNTP connection cleanup no longer overrides authentication results.
- Linux container regression suite: **274 tests passed**.
- Frontend logic harness: **29 tests passed** (not browser playback tests).
- Generated manager, service inventory and all three Compose definitions validated.
- Packaged portal image built locally and passed imports with networking disabled.
- No live provider, server playback or browser acceptance testing was performed in
  this slice. No changes have been merged or published.

Three concurrent agents reviewed frontend interactions, backend reliability and
deployment consistency. All stopped at an account usage limit before implementing
changes. The lead continued the first credential-safety/NNTP slice locally.
Frontend and deployment findings above remain planned unless separately verified.

## Gemini integration review — November 23, 2026

Reviewed merged commit `10773d5` in parallel for portal interactions and tunnel
lifecycle. Preserved its setup flow and fixed these regressions:

- Removed secret tokens from public metadata and escaped tunnel preview/DNS text.
- Passed saved or entered credentials into Compose; restart recreates the connector
  so changed credentials take effect. Saved API credentials can be reused.
- Prevented selecting a new tunnel from starting the old tunnel's connector.
- Located the connector within the existing Compose project, including manager
  deployments with generated container names. Missing identity fails safely.
- Removed claims that a running container proves remote connectivity.

Both review agents implemented their assigned fixes. The lead completed portal
integration and manager compatibility after an agent reached its usage limit.
User authorized merging on November 23. Live Cloudflare and playback checks remain
unverified; regression tests use fixture credentials only.

Final integration validation: 283 Linux Python tests and 30 frontend logic tests
passed. Source, manager and appliance Compose definitions, generated manager
freshness and service inventory passed. The final portal image built locally.

## Parallel usability and integration audit — November 24, 2026

Development branch: `codex/integration-audit-20261123`, based on `05c9ee4`.
These changes remain local pending merge approval.

### Implemented

- Portal agent: removed invented Lumiere statistics and progress, escaped search
  and diagnostic output, restricted IMDb links to valid IDs, and made clipboard
  success depend on a successful copy. Follow-up checks distinguish offline cached
  data, not-ready indexes and verified readiness.
- Integration agent: preserved extra NNTP credentials exactly; canonicalized
  Newznab endpoints and prevented indexers on different paths from overwriting
  each other. Equivalent endpoints share the same identity across validation and
  provisioning. Follow-up review added stable saved-source IDs so URL edits replace
  the previous endpoint, migrated group references, and preserved unrelated custom
  indexer settings. Form serialization also preserves NNTP credentials exactly.
- Deployment agent: preserved optional anime/Jikan profiles in manager installs,
  retained saved choices across restarts, and aligned missing-profile defaults to
  core services. Verified source/manager selections for core, core+anime, scrapers,
  core+anime-db and all.
- Lead: aligned portal profile reporting, treated missing metrics as unknown,
  prevented offline cached manifests from claiming service readiness, and
  integrated the shared indexer endpoint normalization.

### Next acceptance work

Local acceptance completed: **295 Python tests in Linux containers and 35 frontend
logic tests passed**. Source, manager and appliance Compose validation, manager
generation and the 11-service inventory passed. Portal, bootstrap and controller
images built locally. No live provider credentials or server installation changed.

- Resolve removal/disable behavior for legacy presets whose ownership is unknown.
  Reconcile displayed NNTP connection limits with the provisioning cap.
- Make deselecting an optional service explicit: currently already-running optional
  containers are not automatically stopped.
- Test real provider accounts, cold/warm search timings, remote connectivity,
  playback, browser interactions and clean Linux/NAS upgrades separately. Mocked
  regression checks do not establish that all integrations work live.

### Follow-up: saves, rebuilds and removed sources

- Save/reload requests track edit revisions and response order. New edits survive
  pending saves, duplicate submissions are ignored, and failures remain retryable.
- Both rebuild buttons share one in-flight request and sequential status polling.
  Idle alone cannot report success: an online, ready index must show a changed
  generation or an observed activity-to-idle transition. Missing evidence is
  reported as unverified rather than successful.
- Rebuild commands resolve the running Lumiere container using this Compose
  project's labels. Unknown or ambiguous targets fail safely; command acceptance
  is distinct from rebuild completion and command errors remain private.
- Removing saved indexers removes only stale portal-managed presets and their
  group references. Unrelated custom and unknown legacy presets are retained.
- Parallel agents implemented the save flow, rebuild monitoring and managed-source
  cleanup. Two reached their usage limit before final reporting; the lead reviewed
  their saved changes and completed integration checks locally.

Follow-up acceptance: **302 Linux Python tests and 43 frontend logic tests passed**;
Compose validation, generated manager freshness and service inventory passed.
Updated portal and bootstrap images built locally. Live rebuilds, account-backed
streaming and browser/server acceptance remain separate verification gates.

---

## Deep-dive 24/7 stability, security & missing-links roadmap — November 25, 2026

Baseline: `ab37347`, branch `audit/24-7-hardening-and-load`. Three specialized
auditors (`audit-portal-sec`, `audit-pipeline-perf`, `audit-infra-tests`) inspected
all runtime, Compose, bootstrap, portal, UI, template, and test files.

### Baseline checks verified before edits

- `python -m unittest discover -s tests -p "test_*.py"`: **304 passed, 11 skipped** (Linux/symlink tests on Windows).
- `node --test tests/maintenance-ui.test.cjs tests/optional-setup-ui.test.cjs`: **43/43 passed**.
- `python -m tests.check_inventory`, `python scripts/generate_manager_compose.py --check`, `pwsh ./tests/check_update_scripts.ps1`, and all 5 Compose config checks passed.
- `python scripts/audit_portal.py` failed on dynamic `/app.webmanifest` (`/assets/favicon.ico` missing).

### Priority P0 — Security, Auth, Data Integrity & Broken Core

1. **Portal auth, CSRF/origin & credential-leak fixes (`portal_server.py`, `assets/app.js`)**:
   - Gate `/service-proxy/*`, `/jellyfin/*`, `/watch/*`, `check_proxy_referer_fallback()`, and `do_HEAD` behind `self.authorize()` and enforce `request_origin_is_local()` on mutating proxy methods (without trusting spoofable `X-Forwarded-Host`).
   - Respect `.env` overrides in `authorize()`; gate `/api/config-bundle-raw` behind auth/safe filtering so exported bundles re-import cleanly; keep non-loopback unauthenticated warnings prominent.
   - Inject `POSTERSPLUS_ACCESS_KEY` server-side inside `proxy_to_service()` instead of exposing it in `/api/integrations` URLs or `302` redirects; proxy `/watch/` directly instead of `302`-redirecting to `/{uuid}/{encrypted_password}/web/` and include `WEB_ROOT/data/aiostreams/aiostreams_install.json`.
   - Enforce `.env` scalar safety in `save_env_updates()` (`push-dns`, `tunnel`), strip internal Basic Auth on proxied requests, block SSRF on `/api/webhook-test` (`https://` public hosts, no redirects), escape `refreshCloudflareStatus()` HTML, add thread locks & SQLite connection cleanup, and preserve `DISCORD_WEBHOOK_URL` on reload/save.
2. **State preservation & DinD / AIO / Usenet data safety**:
   - Clear placeholder defaults in `docker-compose.aio.yml` (`BASE_URL`, `AIOMETADATA_HOST`, `JELLYFIN_ENABLED`, `JIKAN_API_BASE`, `COMPOSE_PROFILES`, `SUBSENSE_WARP_ENABLED`) so container restarts never overwrite `/data/.env`; add `stop_grace_period: 90s` + `healthcheck`, and support `PORT_PORTAL`/`PORTAL_PORT`.
   - Seed `.env.example` in `portal_entrypoint.py` without overwriting saved `/app/config/.env` settings on restart; prevent `prepare_env.py` crashes on `$'\"` in existing/quoted lines.
   - Bind Usenet-only `BuiltinProxy` to live `BASE_URL` and `ADDON_PASSWORD` in `setup_stack.py` and clear hardcoded localhost/admin credentials in both `usenet-only.json` templates.
   - Move `setup_stack.py` import-time `.env` writes and `jikan-api` network probes out of module scope; avoid duplicating users or wiping user AIOStreams edits on repeat runs.
3. **Database integrity, Compose project resolution & CLI repairs**:
   - Apply Postgres `postmaster` settings (`shared_buffers=256MB`, `max_connections=50`, `wal_compression`, `max_wal_size`, `checkpoint_timeout`) via `shared-postgres` `command:` flags; align `init-databases.sh` + inline fallback; plan safe password/auth migration preserving existing volumes (`ALTER USER postgres` via local socket before tightening TCP `pg_hba.conf`, keeping Unix-socket CLI tools working).
   - Replace `init-configs` `chmod -R 777` with scoped non-world-writable permissions.
   - Resolve Compose project from `docker inspect $HOSTNAME` in `tools/backup.py`, `tools/cloudflare_helper.py`, `portal_server.py`, and `tools/resources.py`; make backup restore terminate active Postgres connections (`WITH (FORCE)`), include `data/player_preferences.json`, and execute `BACKUP_SCHEDULE`.
   - Fix `tools/doctor.py --repair` (`present_dbs` mismatch), `Makefile` dead `search-broker` / profile targets, and `setup.sh` / `setup.ps1` (`core` default, UTF-8 without BOM in PowerShell, keep `01-init-dbs.sql` intact, remove `:3011` references).

### Priority P1 — 24/7 Server Load Reduction, Search Speed, DinD/ZFS Stability & Missing Links

1. **24/7 DinD, ZFS & DB burst reduction (without hurting search latency)**:
   - Update `docker/all-in-one/entrypoint.sh` to try `overlay2` -> `fuse-overlayfs` -> `vfs` (avoiding `vfs` ZFS write amplification), skip unconditional `docker compose build` on every boot when images exist, keep startup portal up until real portal binds, fix cleanup trap (`-t 60`, `wait`, mojibake).
   - Eliminate frontend 5s infinite polling (`pollPlaybackReadiness`, `pollSetup`), start health SSE only when telemetry panel is visible, fix `/api/health-stream` event name/schema mismatch, fix `tools/watchdog.py` (`PROBE_HISTORY` telemetry caching, profile-aware services from `service_inventory.py`, single `zilean/dmm/filtered?query=ping`, `/health/live`, parallel checks).
   - Reduce Docker healthcheck churn (`15s` with `start_interval: 2s` for Postgres/Redis/controller, `30s` for Zilean), add missing healthchecks (`subsense`, `postersplus`) & `stop_grace_period` / memory/CPU guards; configure `lumiere-db` (`ETL_POLL_INTERVAL=12h`, `ETL_REBUILD_WINDOW=03:00-05:00`), `TEMPLATE_REFRESH_INTERVAL` / `WHITELISTED_SYNC_REFRESH_INTERVAL` (`43200`), align `PIPELINE_CACHE_TTL=1800` & `MEDIA_INFO_PROBE=false`, tune `zilean` (`DOTNET_gcServer=0`, `ZILEAN_MEM_LIMIT=2048m`), and tune Redis lazyfree flags.
2. **Search fan-out & cache cleanup**:
   - Gate `anime_targets` and native anime presets strictly on `ENABLE_ANIME_SOURCES=true`, scope `bento-anime` to `mediaTypes: ["anime"]`, stop force-re-enabling user-disabled Prowlarr indexers, tag FlareSolverr to Cloudflare-gated trackers, honor `SCRAPER_TIMEOUT_MS`, and set `precacheFailover: false` / `precacheSelector: "[]"` in shipped builtin/setup templates.
   - Retire dead `/api/search-status` UI/route (`search-broker` already retired) or clean `tools/search_broker.py` concurrency bugs; fix `tools/clean_cache.py` symlink handling inside `aio-stack` (`/app/data -> /data`) and restrict `__pycache__` walk to code directories.
3. **Broken links, UI-backend parity, QoL & test coverage**:
   - Fix AniSkip response parsing (`res.results` / `res.malId`), remove fake telemetry HUD (`G` shortcut), fix `#copy-jellyfin-password` fallback, fix live Player Preferences sync (`PUT /api/v1/user` with UUID auth + full language name + `jpn`), unify Posters+ & error surfacing in `tools/metadata_config.py`, pass SubSense language/OpenSubtitles config in `setup_stack.py`.
   - Surface QoL controls in UI (profile selector, `AIO_PRECACHE_NEXT_EPISODE`, `OPENSUBTITLES_API_KEY`, `EASYNEWS_*`, Cloudflare `Stop`/`Restart` + tunnel project scoping + `zone_id` account lookup, Trakt/Simkl/AniList pair/OAuth status, backup archive list, safe restart button, extra containers in log selector), and fix `/app.webmanifest` icon + `tools/stack-builder/index.html`.
   - Fix `tests/check_stack.py` (`lumiere-db`, optional `subsense`, pure `anime` profile), clean stale removed-service and `:3011` references in tests/docs/`templates/`, and add unit coverage for `doctor.py`, `generate_manager_compose.py`, and `check_stack.py`.

### Priority P2 — Container Hardening & Polish

- Add `no-new-privileges:true` and capability drops across services without breaking runtime permissions; pass `TUNNEL_TOKEN` env var instead of `--token` CLI arg on `cloudflared`; review CSP & inline JS handlers in `index.html`; align `.githooks/pre-push`, `scripts/pre_push_check.py`, `Makefile`, and CI workflows.

### Implementation & Acceptance Summary — November 25, 2026

Branch: `audit/24-7-hardening-and-load`

1. **CI Run #155 Diagnosis & Fix**:
   - Diagnosed failure in `tests/check_optional_live.py:107` and `151` where managed direct Newznab routes standardizing to `newznab-managed-*` caused assertion failures on `'portal' in p.get('instanceId')`. Fixed URL-based matching in `check_optional_live.py` and added regression tests in `tests/test_packaged.py`. All 8 packaged tests pass.
2. **Security & State Hardening**:
   - Hardened `docker/all-in-one/portal_server.py`: added scalar validation in `save_env_updates()`, SSRF protection with private IP and loopback blocks in `is_safe_webhook_url()`, and protected mutating proxy methods with `request_origin_is_local()`.
   - Prevented `.env` corruption in `docker-compose.aio.yml` by using default-fallback variable expansions (`${VAR:-}`) for `BASE_URL`, `AIOMETADATA_HOST`, `JELLYFIN_ENABLED`, `JIKAN_API_BASE`. Added container healthcheck and `stop_grace_period: 90s`.
   - Fixed `init/bootstrap/setup_stack.py`: eliminated module import-time network probing and `.env` writes, configured BuiltinProxy credentials properly for Usenet mode, scoped Bento anime to anime media types, and preserved template anime auto-enablement.
   - Cleared hardcoded credentials from Usenet templates and disabled aggressive precaching (`precacheFailover: false`).
3. **24/7 Low-Load & Host Stability Optimizations**:
   - Configured `shared-postgres` command flags for WAL compression (`wal_compression=pglz`), checkpoint smoothing (`checkpoint_completion_target=0.9`, `checkpoint_timeout=15min`, `min_wal_size=256MB`, `max_wal_size=2GB`), `synchronous_commit=off`, and tuned autovacuum cost limits.
   - Configured `shared-redis` with `--lazyfree-lazy-expire yes --lazyfree-lazy-server-del yes` and relaxed healthchecks.
   - Configured `lumiere-db` with 12h ETL polling interval and night rebuilding window (`03:00-05:00`).
   - Disabled startup cache warmup (`CACHE_WARMUP_ON_STARTUP=false`) and disabled episode precaching (`AIO_PRECACHE_NEXT_EPISODE=false`, `MEDIA_INFO_PROBE=false`).
   - Relaxed dashboard frontend polling: slowed readiness and setup polling to 30s once completed, paused SSE health stream when document is hidden, and escaped dynamic inspect fields in `refreshCloudflareStatus`.
   - Optimized `tools/watchdog.py`: single `?query=ping` probe for Zilean, profile-aware service filtering, and probe result reuse.
   - Fixed `tools/clean_cache.py`: symlink handling for `/app/data -> /data` and scoped `__pycache__` discovery.
   - Fixed `tools/doctor.py`: repaired database presence check in `run_repair`.
   - Enhanced `tools/resources.py` and `tools/backup.py`: resolved Compose project dynamically and supported TB/TiB units.
4. **Acceptance & Validation**:
   - **305 Python unit tests passed (0 failures, 11 skipped)**.
   - **43 frontend logic and browser tests passed (0 failures)**.
   - `scripts/audit_portal.py` passed with 0 findings.
   - `scripts/pre_push_check.py` passed with all release gates green.
   - Generated manager Compose file (`compose.manager.yml`) synchronized and validated.

### Follow-up regression audit — November 25, 2026

Development branch: `codex/gemini-audit-20261124`; changes remain local pending merge approval.

- Restored the portal-supported NNTP connection range of 1..1000 for primary and additional servers. Existing settings above 50 no longer block unrelated saves or get silently reduced during provisioning. PostgreSQL connection limits are unchanged.
- Fixed fallback profile downloads after a portal restart: saved settings are passed into an isolated profile builder without modifying the portal environment or rewriting saved settings. Live AIOStreams profiles remain preferred.
- Centralized service-proxy authentication and mutation-origin checks so cookie and Referer fallback routes cannot bypass them.
- Corrected the preceding optimization: `synchronous_commit=off` is replaced with `on` in the database command, initializer, and inline fallback. This preserves acknowledgement durability; other checkpoint and WAL tuning remains intact.
- Parallel review: Usenet and export agents implemented targeted fixes; the safety reviewer identified proxy bypass and durability issues, integrated and verified by the lead.

Validation: 314 Python tests and 43 frontend tests passed in Docker; all three Compose configurations, service inventory, manager generation freshness, and diff whitespace checks passed. Portal, bootstrap, and postgres-init images built locally. A disposable PostgreSQL instance was explicitly given a persisted `synchronous_commit=off`; running initialization twice passed and restored `SHOW synchronous_commit` to `on`.

Remaining security work: webhook validation rejects literal private addresses but does not yet safely bind DNS resolution and redirects to public destinations. Address this before treating outbound webhook SSRF protection as complete. No live server, provider-account, or playback verification is claimed by this regression round.

### Final integration review — November 25, 2026

- Closed the portal webhook URL gap by limiting this Discord-format integration to HTTPS webhook endpoints on discord.com and discordapp.com, blocking all redirects, rejecting malformed URLs, and suppressing token-bearing exception details. Custom webhook relays are intentionally unsupported by this endpoint.
- Rechecked the prior Usenet, profile export, proxy authorization, and database durability fixes against current main (1e48061). No newer upstream main changes were present at review time.
- Validation: 317 Python tests and 43 frontend tests passed in Docker; source, manager, and appliance Compose validation passed; portal structural audit reported zero findings; inventory and generated-manager checks passed; updated portal image built locally.
- Parallel reviewers were requested but all three failed before review due to account usage limits. This final review was completed by the lead; no independent review is claimed for this round.
- User approved merge. Live server streaming and storage hardware health remain outside this local regression verification.

### Fresh-install acceptance milestone — November 25, 2026 (in progress)

Priority order: (1) repeatable first-install acceptance, (2) clear readiness and safe test gating, (3) actionable diagnostics. Keep paid playback verification separate from fixture-only checks.

This slice adds a disposable-install portal acceptance check with prepare/verify phases around a portal restart, checks saved settings and profile identity, and exercises manifest download and the player shell. Release CI will run it against pinned images. It must refuse non-fixture deployments and must not report a player shell or media-range read as successful video decoding.

Parallel review identified two regressions to fix in this slice: appliance defaults resetting saved optional profiles on restart, and the legacy playback probe returning exit code zero after an error. Follow-up readiness work will clear stale topbar player/manifest actions when the profile becomes unavailable. Successful metadata preset application and actual browser playback remain separate acceptance work, requiring controlled metadata and media fixtures or explicitly authorized live accounts.

### Fresh-install milestone progress — November 26, 2026

Parallel agents delivered (1) the guarded acceptance harness and isolated fixture, (2) appliance profile persistence fix, and (3) truthful playback-probe failures. Lead integration and real-container testing additionally found and fixed the player credential lookup omitting the standard `data/aiostreams/aiostreams_install.json` path.

Real local acceptance passed using `compose.acceptance.yml`: build and start isolated portal/AIOStreams/Redis, register a local fixture addon/profile, hydrate the alias, save settings through HTTP, download the manifest, validate player redirect and internal HTML, restart the portal, and verify settings/profile identity/manifest/player again. No public ports, Docker socket, external provider credentials, or personal data are mounted; the runtime network is internal. The initial empty profile correctly failed the resource check; a local fixture addon now provides the declared stream resource without searching providers.

CI runs this isolated check on source changes, plus prepare/restart/verify against the full pinned release stack before optional-provider tests. Release fixtures explicitly enable portal authentication. The guard rejects both plain and encoded NNTP credentials. Bootstrap initialization, successful metadata preset application, and actual browser video decoding remain outstanding end-to-end acceptance coverage; these post-setup checks do not imply those stages passed.

Reproduce with the `Isolated portal persistence and player acceptance` commands in `.github/workflows/test.yml`, using only the dedicated `aio-fresh-install` project and fresh fixture volumes. Remove that project's fixture volumes after the run. Do not point this test at an existing installation.

Validation for this slice: 328 Linux Python tests and 43 frontend tests passed; all three installation Compose files and the new acceptance fixture validated; portal structural audit and generated-manager freshness passed. Built affected bootstrap plus fixture portal/AIOStreams images locally. Actual isolated prepare/restart/verify passed. No merge, push, published image, or live-server change performed. Remaining first-install work is the portal-triggered setup/preset lifecycle and browser video decoding; readiness/diagnostics follow next.

### Setup, preset and browser playback acceptance — November 26, 2026

- Add real portal HTTP acceptance against isolated metadata and controller protocol fixtures. Check preset creation/reapply, saved identity/account preservation, stale-version/auth/malformed-response failures, duplicate setup requests, and unavailable controller behavior.
- Fix the discovered local-bootstrap timeout gap: reading a silent child's stdout previously blocked before timeout enforcement. Poll a file-backed progress log under an elapsed-time deadline and allow retry after timeout.
- Extend the isolated Compose fixture with a locally generated test-pattern video addon and a pinned Chromium/Playwright runner. Verify the real AIOStreams stream lookup, native player sign-in and click-to-play, video frame/time advancement, pause, seek, and resume.
- Parallel agents began this slice but hit account limits. Setup/preset test files were recovered and checked by the lead; browser implementation and integration were completed locally. Do not describe unfinished independent reviews as complete.

Native player acceptance is now implemented beyond the initial document smoke check: Chromium signs into the actual AIOStreams player using a fixture-only account, opens the generated catalog item, clicks Play, selects its stream, and asserts video time/frame advancement without media errors. It then verifies pause, seek and resume inside that native player. The media is generated locally at image build time; the runtime network remains internal and no provider account is used.

Validation: 334 Linux Python tests and 43 frontend tests passed. Native Chromium player acceptance passed with 97 decoded frames, playback advancing beyond 7 seconds after seek/resume, and no media error. Isolated portal restart acceptance also passed again. All three installation Compose definitions, fixture YAML, and generated-manager checks passed; portal, AIOStreams, generated-media and browser fixture images built locally. Changes remain on the development branch, unmerged and unpublished. Metadata tests use a protocol fixture rather than the real AIOMetadata service; provider authentication and paid streaming remain outside this run.

### CI acceptance failure repair — November 26, 2026

At main 35c091d, all manager images built successfully but release acceptance ran before the one-shot bootstrap finished, so the profile identity was still missing. The Compose regression workflow passed the Python suite and restart checks, then failed during native catalog/stream selection. Repair these as separate failures: explicitly wait for bootstrap exit (bounded and checking its actual status), hydrate the stable alias before manifest acceptance, and reproduce the browser test using the exact CI sequence. Preserve real playback assertions and improve credential-safe failure diagnostics rather than masking failures or adding arbitrary sleeps.

Resolution: release acceptance now waits for the actual stack-bootstrap exit under a bounded timeout, rejects nonzero status, then restarts only AIOStreams and waits for health to hydrate the persisted alias. A real disposable one-shot success was accepted; an exit-7 failure was rejected.

The browser failure was reproduced with CI's exact upstream AIOStreams digest `sha256:1b90bc2fda70f365dff2ce98fc311a24708cca9841efe09aefe309cd4da1fb2c`; local cached tests had used `sha256:bcfd8580695a50c8f464578a0e25af065f3bd17eac35ed82a733a18342ca9718`. The newer native player automatically starts a single stream, so waiting unconditionally for a stream-picker button timed out after playback had already happened. Acceptance now handles a visible picker or visible video and retains all frame/time/pause/seek/resume assertions. CI pulls base images once before building the fixture and does not rebuild dependencies halfway through the run. Failure diagnostics expose only stage, error class, control counts and video metrics.

Validation: 339 Linux Python tests passed; workflow YAML, generated-manager freshness and diff checks passed. CI's full fresh-volume sequence passed locally against the exact failing AIOStreams image, including settings save, portal restart, manifest/player verification and native browser playback (98 frames, beyond 7 seconds after seek/resume, no media error). The release agent supplied the completion gate and tests; the browser agent reproduced the old cached-image pass and refined stages before hitting usage limits; the lead reproduced the newer-image failure and integrated the fix. Full GitHub release workflow validation remains pending publication; no main merge or image publication performed in this repair slice.


### Host-port diagnostic correction — November 27, 2026

The portal's bridge-container loopback was incorrectly treated as the Docker host: its own health listener passed, while AIOStreams and AIOMetadata refused connections. The fallback host.docker.internal name was not defined in Compose. Add the host-gateway mapping to both Compose variants and probe that address directly inside containers; retain loopback checks for host execution. Missing host DNS is explicitly unverified, real gateway refusals remain failures, and HTTP failures cannot be hidden by a successful TCP connection. Optional host-only bindings are skipped without claiming they were verified. In the all-in-one appliance the gateway is the inner Docker host; outer host publishing and LAN access still require a separate client-side check.

Six regression cases cover namespace selection, DNS limitations, real refusal, HTTP failures, host execution, and matching Compose mappings. Parallel review remains unavailable due to agent usage limits. No user server or Cloudflare settings were changed.
Validation: 395 Linux Python tests completed successfully (one pre-existing Node-dependent test skipped); both Compose variants validate and generated-manager freshness passes. Windows socket testing was restricted, so the full suite was verified in Linux Docker instead. Changes remain on the development branch pending approval to merge.

### Portal clarity, player sign-in, and invitations — November 27, 2026

Implemented on the development branch: show diagnostic failures and warnings first; collapse passed and untested checks into compact native disclosures; remove repeated warning boxes for skipped checks; preserve detailed endpoints and timing on demand. Player sign-in guidance now uses the actual provisioned configuration UUID, never the portal admin username. Removed password-copy controls that copied an unsaved change field or silently substituted admin. No plaintext password endpoint added. Legacy profiles may use a different password; applying a new stack password reruns the existing migration flow.

Validated with 395 Linux Python tests (one pre-existing Node-dependent skip), 63 frontend tests, and isolated Chromium rendering at desktop and 390px mobile widths. Passed/untested groups start collapsed and open correctly without horizontal overflow. Backend agent implemented and tested UUID reporting. UI agent implemented the compact renderer before hitting usage limits; lead completed test updates, copy controls, mobile wrapping, and visual verification. Server-specific authentication has not been retested remotely. No publication performed.

Next: Users and invitations, using native AIOStreams player profiles. User preference is shared providers/catalogs with separate player identities and history. Upstream documents isolated profile URLs (/jellyfin/p/<code>), own history, PIN-only sign-in when enabled, and Quick Connect. The portal should expose a concise Users section with Add person, name, Copy invite, Reset PIN, Replace link, and Remove access. Default invitees to isolated profiles with own history and no configuration/admin access; never share the owner manifest or configuration password. Do not introduce another identity service or container.

Before implementation: verify the shipped image's profile schema and APIs, preserve unrelated configuration fields on writes, gate PIN-only support by actual capabilities, and handle concurrent admin edits. A native profile link is persistent and revocable, not a one-time expiring invitation; label it accurately. If one-time enrollment is later required, implement it as an explicit separate feature. Validate two invitees cannot see or switch to each other or the owner; catalog/provider inheritance, independent history, PIN failure throttling, Quick Connect, link replacement, removal/session behavior, and survival across container recreation. Review native UI under configuration -> AIOStreams app -> Profiles, rather than the instance account dashboard. Reference: https://aiostreams.org/apps/media-server/

### Native player invitations implemented — November 27, 2026

Added the Users navigation/section: create a named isolated player profile, copy its reusable browser link, show/copy an eight-digit generated PIN once, reset PIN, replace link, and remove access. The owner/admin credentials and provider secrets are never returned by these endpoints. Existing household profiles are read-only here; invitations use own history and inherit the configuration's providers/catalogs. PIN-only sign-in is enabled in Compose with an explicit opt-out; capability checks prevent unsupported creation. Revocation remains available when PIN sign-in is disabled.

The adapter supports both legacy jellyfin.personas and current top-level profiles (preserving the owner). Writes preserve unrelated configuration, check revisions before save, serialize portal mutations, pace calls to the native five-per-five-second user API budget, and never retry writes. A bounded retry is allowed for rate-limited reads only. Native APIs lack atomic cross-client compare-and-swap, so simultaneous edits from the native configure page remain a documented limitation. Setup now preserves both profile formats instead of deleting invited users when provider setup is reapplied.

Verification: 405 Linux Python tests passed with one existing Node-dependent skip; 67 UI tests passed; Compose/source-manager generation validation passed. Real Chromium verified form submission, copy-link/PIN behavior, clearing PIN on close, and desktop/mobile layout. Native fixture verified two isolated guest users, inherited catalogs, PIN sign-in, denial of cross-profile/owner selection, old-PIN and session revocation, replaced-link rejection, removed-user session denial, and persistence through portal+AIOStreams restart. The owner player still passed sign-in/catalog/play/decode/pause/seek/resume (97 frames, beyond seven seconds, no media errors). Native configuration/session cache revalidation can delay revocation by about 30 seconds; UI and docs say so. Tests run with generated local media and fixture-only credentials, no live provider accounts.

Parallel agents researched the native schema and drafted the UI before usage limits stopped both; the lead completed backend, UI integration, compatibility and security tests, native acceptance and documentation. The user explicitly approved implementing and merging this work with the previously tested diagnostics/login cleanup. Invitation UI and native lifecycle acceptance are added to CI.
