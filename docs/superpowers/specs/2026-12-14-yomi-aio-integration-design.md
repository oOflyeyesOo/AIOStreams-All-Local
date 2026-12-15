# Yomi AIO integration design

## Intent

Make Yomi a complete, lean replacement for the PHP-backed Jikan service used
by AIOStreams and AIOMetadata. Compatibility matters more than retaining the
old implementation: the target is to make Yomi work, then remove the PHP
runtime and its database/search sidecars from the final stack.

## Goals

- Implement the Jikan v4 GET behavior AIOMetadata actually uses, preserving
  the existing API base URL shape and response contracts.
- Integrate one Yomi Node + SQLite service into both the Compose stack and
  packaged/all-in-one image.
- Remove runtime-only PHP, MongoDB, and Typesense dependencies once coverage
  and integration checks pass.
- Keep cache state persistent and health/readiness observable.

## Non-goals and anti-goals

- No permanent dual-provider or rollback architecture.
- No PHP artisan seeding, Mongo/Typesense, hosted API fallback, or scheduled
  MAL-wide indexer in the final Yomi service.
- Do not delete existing Mongo data or volumes as a side effect of migration.
- Do not publish images, push AIO changes, or merge to main without explicit
  approval.

## Current compatibility evidence

AIOMetadata sends GET requests for:

- Anime search/discovery with query, genres, producer, dates, ordering, type,
  status, rating, score, and pagination filters.
- Anime `/full`, `/episodes`, `/videos/episodes`, `/characters`, and
  `/relations`.
- People detail and `/full`; producer list/search; filtered schedules.
- Seasons archive, current, upcoming, and year/season; top anime; anime genres.

Yomi currently covers anime search, full/short anime detail, characters,
producers, seasons archive/current/year, top anime, and anime genres. The
observed route gaps are anime episodes, episode videos, relations, people,
filtered schedules, and upcoming seasons. Top-anime pagination also needs
correction to MAL's `limit=50*(page-1)` offset behavior. Search filter parity
must be checked against the exact AIOMetadata parameters, especially
`max_score`.

The existing service identity can remain stable: `jikan-api:8080`, host port
8001, and `JIKAN_API_BASE=http://jikan-api:8080/v4`. AIOMetadata container
environment values override per-profile Jikan URLs. Yomi requires only a
writable SQLite path, not PHP, MongoDB, or Typesense.

## Approaches

1. **Immediate in-place replacement.** Implement the missing routes and swap
   the existing service. This avoids temporary duplicate resources, but makes
   end-to-end compatibility diagnosis less isolated.
2. **Temporary parallel validation, then replacement (chosen).** Add Yomi as
   a temporary Compose service while the current PHP API remains only as the
   test baseline. Point AIOMetadata at Yomi during focused validation. Once
   all required calls and packaged-image checks pass, replace the PHP service
   under its existing DNS/port and remove PHP/Mongo/Typesense runtime
   dependencies. The parallel phase is a test fixture, not a rollback plan.
3. **Permanent dual providers.** Reject: it increases the footprint and
   operational complexity, contrary to the single-install slim-stack goal.

## Integration constraints and implementation calls

- Keep the service DNS name, container port, host port, `/v4` base path, and
  portal/AIOMetadata wiring stable.
- Run Yomi on Node 24, non-root, with SQLite under the existing persistent
  data area (new dedicated Yomi path/volume; leave old Mongo data untouched).
- Use `/health` for service health checks. Replace artisan seed checks with
  Yomi-aware readiness/warm-up behavior; normal requests populate its cache.
- Keep temporary canary configuration separate from the final Compose
  definition so the final install contains only one Jikan implementation.
- Update packaged Docker build, bootstrap/controller, portal probes, docs, and
  focused tests consistently; avoid changing unrelated AIO behavior.

## Acceptance criteria

1. Every AIOMetadata Jikan request family above has a Yomi route and contract
   tests for relevant parameters, paging, success/error shapes.
2. The actual AIOMetadata integration path completes representative anime
   search/discovery, detail, episode/video/character/relation, people/producer,
   schedule/season, top, and genre requests against Yomi.
3. Yomi runs under the existing `jikan-api` address with persistent SQLite;
   health probes pass; apply/startup no longer invokes PHP artisan.
4. Final Compose and packaged builds contain no PHP Jikan runtime, MongoDB, or
   Typesense service dependency; existing data is not deleted.
5. Focused regression tests, Node tests, quiet Compose validation, and image
   build/smoke checks pass. AIO changes stay local on
   `redesign/portal-shell`; no image is published and nothing is pushed to AIO
   main without approval.

## Open to the builder

- Determine route-specific response shapes from the v4.2.4 API and actual
  AIOMetadata consumers; do not assume endpoint names alone prove parity.
- Decide the smallest temporary canary override that exercises the real
  AIOMetadata container without changing the final service contract.
- Preserve existing database files/volumes; only remove service definitions
  after final validation, never remove stored data.

## Implementation status (2026-12-14)

Implemented and live in the local stack (AIO commit `2433008`, branch
`redesign/portal-shell`, local only — not pushed, no image published):

- Yomi `af2e8d0` serves as `jikan-api` (8080 internal / host 8001,
  `JIKAN_API_BASE=http://jikan-api:8080/v4`), built by
  `docker/yomi/Dockerfile` (pinned fork ref, mirrored by the packaged
  `jikan-api` stage). SQLite cache persists in `./data/yomi`.
- PHP Jikan, MongoDB and Typesense service definitions removed from
  `docker-compose.yml` and the generated `compose.manager.yml`;
  controller seeding detects Yomi via `/health` and skips artisan.
  Old `./data/jikan-mongo` / `./data/jikan-typesense` directories were
  left untouched on disk.
- Verified from inside the `aiometadata` container: anime search,
  `/anime/{id}/full`, seasons, genres, top, characters and producers
  all return 200. Web-player baseline after the switch unchanged
  (`kitsu:1` Cowboy Bebop, 26 videos).
- `/v4/top/anime` pagination corrected to MAL's `?limit=<offset>`
  contract (page 2 no longer repeats page 1; exact
  `last_visible_page` from MAL's final chunk).
- Test evidence: Yomi `npm test` 27 pass; AIO portal 207, controller 49,
  packaged 14, appliance 15, watchdog 34 pass; quiet Compose validation
  exit 0 for both compose files. Five `test_reachability` errors are
  pre-existing on the Windows host (identical with this change stashed).

Orphan `JIKAN_TYPESENSE_API_KEY` generation was removed from
`tools/env_secrets.py` and the example env (fresh installs no longer
generate it; existing values are untouched, and the portal still
excludes it from config bundles for legacy installs). The Proxmox
installer script still writes the now-unused variable — harmless, left
for a separate pass. Yomi strict pagination (`page`/`limit` 400s) and
the recommendations `items` shape landed in fork `a247878` (live,
verified: defaults 200, `page=abc`/`limit=26`/`limit=51` 400,
recommendations 100/page with `items`). Next scope: the follow-on
richer-catalog/metadata adapter (internal catalog/meta addon, no new
streams).
