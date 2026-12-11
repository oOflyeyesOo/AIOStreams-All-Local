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
- [~] **Phase 1b — Structural hardening (stage 1 done).**
      - [x] C1 stage 1: the portal no longer calls Docker directly. Logs,
        LumiereDB rebuild, the docker-ready probe, and restarts route
        through scoped controller endpoints (`/logs`, `/rebuild-lumiere`,
        `/docker-ready`, existing `/restart/<service>`), allowlisted and
        bound to the controller's own Compose project. The uncontrolled
        `docker compose restart` fallback is gone (503 with guidance).
        Every production variant runs the controller; only the acceptance
        fixture does not, and it has no Docker socket either.
      - [ ] C1 stage 2: move telemetry Docker access (`tools/watchdog.py`
        stats/inspect/restart, `tools/resources.py`) behind the controller
        with dual mode (controller socket when present, host Docker
        otherwise), then remove the socket mount and the `docker-cli`
        install from the portal service and move the packaged portal image
        off the `docker:29-cli` base. Then: non-root, `cap_drop: [ALL]`,
        read-only rootfs with writable `/data` only.
      - [ ] M5: postersplus admin key via header, not a URL query.
      - [ ] M4: mask URL-embedded secrets in `/api/env` (ships with the
        page forms rebuild and `*_SAVED` indicators).
      - [ ] M6: real CSP (needs live validation).
      - [ ] L2: password denylist and minimum length.
- [ ] **Phase 2 — Portal shell.** Eight pages, hash routing, top bar,
      shortcuts 1–8, save bar, mobile nav; existing sections move unchanged.
      `audit_portal.py`, `test_portal_dom.py`, and the navigation
      `*.test.cjs` suites are updated in the same change, deliberately.
- [ ] **Phase 3 — Page-by-page rebuild.** One batch per page against the
      coverage matrix above; each batch updates its tests.
- [ ] **Phase 4 — LXC & ops.** Port the unmerged
      `fix/lxc-wizard-storage-bridge-indexers` fixes; make the update flow
      survive dirty checkouts (a modified `README.md` currently blocks
      `git pull` inside the LXC); evaluate `cleanup/lxc-sizing` for the
      stremthru restart/heartbeat behavior.
- [ ] **Phase 5 — Validation.** Full Python + Node suites locally, the
      `navigation-tests` browser flows, then a live stack run with real
      provider keys. Keys stay on the host: never in commits, reports, or
      screenshots.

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
- The heaviest browser checks (`navigation-tests`) do not run in CI; run them
  locally before declaring any shell change done.
