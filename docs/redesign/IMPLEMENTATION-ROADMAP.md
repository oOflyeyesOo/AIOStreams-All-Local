# Portal rebuild: implementation roadmap

Status of record for the portal redesign. Read this before editing the portal,
and update it when a phase completes. Branch: `redesign/portal-shell`.
Last updated: 2026-12-11. `AGENTS.md` rules apply throughout: no merge or push
to main, and no image publication, without explicit owner approval.

## Target information architecture (amended)

Owner decision (2026-12-10): the nine boards in this folder remain the visual
language, but the IA is amended to **eight pages**. No dedicated Setup page and
no Quick-settings hub: every setting has exactly one contextual home, and
Home carries a stateful get-started checklist that replaces the wizard.

| Page | Absorbs | Notes |
| --- | --- | --- |
| **Home** | Overview, manifests, playback test, setup progress panel + setup logs | Checklist with deep links replaces the Setup wizard |
| **Streaming** | Step 2: one mode selector, debrid, Usenet, NZB indexers, EasyNews | Kills the `#source-profile` duplicate |
| **Catalog & playback** | Step 3: template + metadata keys, search sources, playback prefs, tracking, subtitle keys | Template selector is the only template editor; toggles must not silently rewrite it |
| **Extras** | Anime (one suite toggle + explicit sources), Live TV, AniSkip | Anime cluster collapses from five controls to two |
| **Remote access** | Step 1: scope, canonical `BASE_URL`, derived proxy snippets, one Cloudflare origin editor, tunnel/DNS | `BASE_URL` is canonical; `#proxy-url` derives from it |
| **Services & Health** | Services + Diagnostics merged: fleet grid, telemetry, watchdog, logs/Stats-HUD/LumiereDB dialogs, **profile recommendation card** | Same fleet, one page |
| **People** | Player users | `#player-users` must remain a direct-child `<details>`: the one-time PIN display depends on the toggle event |
| **Tools** | Maintenance, backups + rollback recovery, encrypted bundle, profile exports, cache, presets | All previously homeless features land here or on Services & Health |

Keyboard shortcuts become 1–8. The sticky save bar, top bar, mobile bottom
nav, and apply progress panel are requirements, not mockup details.

### Board corrections required before page work

- `catalog-playback.html` invents a "MyAnimeList client ID" input and three
  separate sign-in buttons the backend does not have (violates Rule 3).
- `health.html` omits the existing Profile recommendation card.

## Phase status

- [x] **Phase 0 — Recon.** Four audits (feature loss, dependency contracts,
      consolidation, security) plus the LXC metadata-bug root cause.
- [x] **Phase 1a — Quick hardening** (`aaba06f`, `5403549`): controller builds
      locally-built images before `--no-build` apply; auth fails closed;
      `/templates/` behind login; `/api/config-bundle-raw` POST-only; request
      logging strips queries; log redaction covers `/jellyfin/` and the
      Xtream username; aio appliance portal binds loopback by default.
- [x] **Phase 1b — Structural hardening (C1, M5, L2 done).**
      - [x] C1: the portal container no longer has a Docker socket. All four
        in-container docker users (watchdog, resources, backup,
        cloudflare_helper) route through `tools/docker_transport.py`: host
        mode runs Docker directly, container mode posts to the controller's
        shape-allowlisted `/docker-run` (restarts scoped to this project's
        services; exec limited to this project's shared-postgres; logs
        project-bound). The tunnel compose lifecycle runs controller-side
        via `/tunnel`. The uncontrolled restart fallback is gone. The
        packaged controller images carry the transport module.
      - [x] M5: the postersplus admin key travels via a scoped HttpOnly
        cookie that the proxy exchanges upstream — never in a URL — and the
        literal `admin` fallback is removed.
      - [x] L2: portal passwords require 12–64 characters, reject digits-only
        values, and refuse a common-password denylist.
      - [x] M4: mask URL-embedded secrets in `/api/env` (URL and client-id
        values are exposed only as `*_SAVED` flags; the NZB indexer URL
        keeps its `apikey` query stripped).
      - [x] M6: strict CSP; non-root + `cap_drop: [ALL]` + read-only rootfs
        for the source portal; non-root packaged portal (`aioportal`),
        now built on `python:3.15-alpine` instead of `docker:29-cli`
        (`a6956fb`). Live validation still pending (Phase 5); a non-root
        portal in source mode is deferred (opt-in, host-owned checkouts).
- [x] **Phase 2 — Portal shell (done).** Eight pages, no Setup page, no
      Quick-settings hub: Home keeps a stack status & connect card, the
      three Setup steps live on Streaming / Catalog & playback / Remote
      access, anime and Live TV moved to Extras, Services and Diagnostics
      merged into Services & Health, keyboard shortcuts are 1–8, and
      moved setup controls keep serializing with `#setup-form` through
      stamped form attributes. Dirty tracking is delegated at the document
      level for anything inside a portal page. `audit_portal.py`,
      `test_portal_dom.py`, and the navigation `*.test.cjs` suites were
      updated in the same change, deliberately. The old `#setup` and
      `#health` hashes alias to their new pages.
- [ ] **Phase 3 — Page-by-page rebuild.** One batch per page against the
      coverage matrix above; each batch updates its tests. Includes the
      board corrections (remove the invented MAL client ID, add the
      Profile recommendation card), step-heading rewrites, the M4
      URL-secret masking with `*_SAVED` indicators, and removing the
      retired stepper markup.
- [x] **Phase 4 — LXC & ops (done).** The wizard-fixes branch is merged
      (its content was already ported by earlier sessions; the merge nets
      the guided-keys test coverage and resolves the script conflicts in
      favor of the newer UFW reload fix). The LXC sizing bump (8 GiB RAM
      default) was already in the lineage. `/api/update-plan` now leads
      with the stash-pull-pop sequence so a dirty checkout (the modified
      README.md your LXC hit) no longer blocks `git pull` mid-update.
      Two merged guided-keys tests read `/dev/tty` and fail under
      Git-Bash on Windows — environmental, green in Linux CI.
- [x] **Phase 5 — Validation (done).** All suites green locally: 172 Node
      UI tests, `audit_portal.py` clean, 300+ Python tests (two known
      Windows-environmental failures that pass in Linux CI: the playback
      endpoint test and two `/dev/tty` guided-keys tests). Live validation
      ran the new code as an isolated Compose project with real provider
      keys: eight-page shell served behind required auth, save-and-apply
      completed through the controller, the AIOMetadata profile generated
      **85 catalogs** (TMDB/Trakt/TVDB/MAL/AniList), and the four-step
      playback test passed with a live Premiumize key (auth, 22 resolved
      streams, HTTP 206 media range read). Two further production bugs
      were found and fixed during live validation: the Posters+
      availability probe (403/404 on the probed paths) that silently
      skipped the metadata profile on every apply, and recreate-then-probe
      warm-up impatience in the bootstrap. Known dev-machine follow-up:
      `daemon_host_path` in the controller targets Docker Desktop's
      `/run/desktop/mnt/host/...` mapping, which the freshly updated
      Docker Desktop rejects for BuildKit contexts; production Linux is
      unaffected. Remaining hardening for a future pass: real CSP,
      non-root portal container, packaged portal image off the
      `docker:29-cli` base, and the NZB indexer URL masking (M4
      sibling) — all landed in `a6956fb` / `ef0acca`; a non-root
      portal in source mode remains deferred (opt-in).

- [ ] **Phase 6 — People, Roadie and Easy grabs (user-approved backlog).**
      External donors mined: AIOHub (people model), easy-aiostreams
      (portal patterns), usenetroadie/roadie (usenet logic).
      - People become AIOStreams child configs (`parentConfig`), created
        within AIOStreams; the child password is the addon password
        (proven live on pinned 2.38.1: create 201, manifest serves all
        92 catalogs, delete 200). Permission tiers ride
        `parentConfig.mergeStrategies`: Locked = inherit everywhere +
        `fieldOverrides` for personal fields only; Customizer =
        presets/services extend, filters/branding override. Default
        person entry is the AIOStreams web player; the Jellyfin persona
        mechanism stays intact and read-only in the portal. Portal
        keeps a small registry (person -> uuid/encryptedPassword)
        beside `aiostreams_install.json`. **Slice 1 DONE:** `tools/people.py`
        (registry + paced admin create/delete, alias profile per person so
        links are the short portal forms `/{username}`, `/u/{username}/web/`
        and `/u/{username}/manifest.json` (jellyfin/stremio-free; the
        portal rewrites to AIOStreams' native mounts behind its auth
        gate, native `/stremio/u/{username}/…` and
        `/jellyfin/u/{username}/web/` forms kept as fallbacks) — proven live on 2.38.1: alias
        serves instantly without env/restart and dies on profile delete),
        `/api/people` + piggybacked `people` on `/api/player-users`, People
        section UI (tier select, Open Web Player default, copy short
        install/configure links), registry added to backup allowlist.
        Per-person AIOMetadata profiles and addon-password-rotation repair
        for children DONE (`fea1849`).
      - Roadie usenet grabs: backbone-aware backup warnings DONE
        (`tools/usenet_backbones.py` generated from Roadie's MIT dataset
        with attribution; `backbone_warnings()` in usenet_config warns at
        network level when a backupOnly server shares the primary's
        backbone and at owner level when it only shares the company;
        surfaced as `USENET_BACKBONE_WARNINGS` in `/api/env` and rendered
        under the extra-servers editor), NNTP "busy is not bad
        credentials" distinction DONE, and indexer validation DONE
        (caps probe now followed by one tiny search that proves the key —
        Newznab error codes 100/101/102 reject — and `apilimits` daily
        API/grab quotas are parsed and reported; the bootstrap half (main/fallback
        Prowlarr tags + sequential groups queried only below a result
        threshold) is DONE with FEAT-5).
      - Easy portal grabs: request-flow status strip DONE (`#service-status-strip`
        above the service grid: headline — All running / N need attention —
        plus one status dot per enabled service in chain order,
        rendered inside `refreshServices`); per-browser themes DONE (topbar
        `#theme-select`: System/Dark/Light/Ocean/Ember, stored in
        localStorage `aio-theme`, resolved onto `<html data-theme>` by a
        pre-paint inline head script, token overrides in app.css);
        cross-service Log alerts digest DONE (`#log-alerts-card` under the
        status strip: latest warning/error lines from enabled services'
        recent logs, tap a row to open that service's logs, session-only
        Dismiss; refreshed throttled from `refreshServices`); AIOStreams
        version/update line DONE (card badge shows `v{current} · ↑ v{latest}`
        in amber when the cached GitHub latest-release probe —
        `get_aiostreams_latest_version`, 24h success / 1h failure cache —
        is newer than the running version from `/api/v1/status`);
        setup-state dots DONE (each service card shows ● Set up /
        Not responding / Not set up from the integrations probe's
        `setupState`, so optional-off services read at a glance);
        Card fold memory DONE (each service card has a ▸/▾ toggle;
        folded state persists per browser in localStorage
        `aio-card-fold`);
        Persistent Activity journal DONE (portal backup/restore/prune
        actions appended as JSONL via `tools/activity.py` and shown
        newest-first on the Tools page from `/api/activity`; durable
        across restarts, self-trimming); Remote-access DNS-points-here
        verdict DONE (reachability resolves the public domain:
        Cloudflare-edge resolution is correct for Tunnel/proxied
        setups, direct resolution must match this server's public IP,
        unknown hosts stay quiet); backup retention DONE (newest 7
        scheduled kept, labeled manual/pre-update archives are
        prune-protected) with restore preflight (the portal refuses
        doomed restores before overwriting anything and reports archive
        contents). Roadie's fingerprint
        merge for non-destructive apply stays deferred unless
        apply-clobbering actually bites.
      - Dead-code inventory closed: Parts 1-6 executed, Search Broker
        and the stale six-page browser tests retired.
      - Container trim DONE: the `init-postgres` one-shot service is
        removed from both composes (databases are created by
        `init/postgres/01-init-dbs.sql` on first volume init; the
        repeat-safe `init-databases.sh` stays for the test compose).
        `init-configs` (seeds the Prowlarr API key before first boot)
        and `stack-bootstrap` (fresh-install provisioning) are kept —
        their stopped residue after setup is by design. The controller
        apply now tolerates a failed applications up-step (warns and
        continues to bootstrap) instead of the old SubSense-only
        special case.
      - Database pass DONE (first slice): the unused `aio` superuser
        creation (hardcoded password) is removed from `01-init-dbs.sql`
        and the auth test now scans that file too; the live role was
        dropped on the validation stack. Existing volumes keep the role
        until dropped manually. Audit notes: shared-postgres tuning is
        already in compose command flags; Jikan Mongo collections are
        tiny seeded sets with only app-created indexes; unused-index
        stats were not trusted for drops (stats reset on restart).

## Frozen contracts

- Keep every existing element id; scripts and tests resolve by id, and the
  save flow serializes `#setup-form` by id.
- `#player-users` stays a direct-child `<details>` (PIN display).
- The API allowlists are fail-closed: new routes must be added to
  `PORTAL_API_GET_PATHS` / `PORTAL_API_POST_PATHS` and to `audit_portal.py`
  coverage.
- `/healthz`, `/ready`, `/watch/` shapes, and the controller
  `control_request('/apply','/status')` protocol have external consumers
  (compose healthchecks, `tools/doctor.py`, `tools/release_manager.py`).
- `dashboard.html` must survive: Docker builds copy it, and `/dashboard`,
  `/admin` alias to it.
- The former Playwright browser navigation checks were retired with the
  six-page shell they pinned; the Node UI suites cover the current shell
  contract (`node --test tests/*.test.cjs`).
