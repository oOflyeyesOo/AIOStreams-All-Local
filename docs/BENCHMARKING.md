# Whole-system benchmarks

Use the benchmark command against an already-running installation:

```sh
./setup.sh benchmark
# PowerShell:
.\setup.ps1 -Benchmark
```

The command runs inside `aio-portal`, so it uses the private Docker network and
the Docker socket already mounted for the appliance. It writes timestamped JSON
and Markdown reports under `data/benchmark-reports/` (the portal's `/data`
mount), and prints the human-readable report. The output folder is ignored by
Git.

## Default run: local and read-only

The default workload takes three serial samples per local health probe, with a
three-second per-request timeout. Both values are bounded:

```sh
docker exec aio-portal python3 /app/tests/benchmark_system.py --runs 5 --timeout 4
```

`--runs` accepts 1–10 and `--timeout` accepts 0.1–10 seconds. The probes cover
Portal, AIOStreams, Prowlarr, FlareSolverr, Zilean, AIOMetadata, Anime Kitsu, Posters+,
SubSense, StremThru, LumiereDB, shared PostgreSQL, and shared Redis. The local
search case is one indexed Zilean lookup per sample. The benchmark also reads
the installed AIOStreams profile (if locally available) to inventory enabled
preset types and provider services; it keeps credential values, manifest URLs,
and profile bodies out of the report. Services absent from the resolved Compose
project are marked skipped rather than failed, so optional profiles do not
produce false outages.

Docker metrics are a single point-in-time CPU/memory/PID snapshot. Container
create-to-start intervals are included when Docker exposes lifecycle metadata;
these are not service readiness times. No containers are restarted, no cache is
flushed, and no configuration, media, or database rows are changed. Health
probes and a local Zilean query are not provider search or playback tests.

## Provider and source coverage

The repository supports a broad set of optional integrations. The exact
enabled presets in a particular installation vary by profile and user
configuration; the report inventories the installed profile rather than
assuming every integration is enabled.

| Method family | Repository-backed integrations | Relevant local configuration |
| --- | --- | --- |
| Torrent discovery | Prowlarr indexers; native Torrentio; Zilean DMM lookup; LumiereDB; optional Anime Tosho, nekoBT, and TsukiHime presets | `PROWLARR_API_KEY`, `ENABLE_TORRENTIO`, `ENABLE_DMM`, `ENABLE_ANIME_SOURCES`; indexer credentials live in Prowlarr |
| Account/library search | Real-Debrid, TorBox, AllDebrid, Premiumize, Debrid-Link, EasyDebrid, Offcloud, Seedr, StremThru Store | `REALDEBRID_API_KEY`, `TORBOX_API_KEY`, `ALLDEBRID_API_KEY`, `PREMIUMIZE_API_KEY`, `DEBRIDLINK_API_KEY`, `EASYDEBRID_API_KEY`, `OFFCLOUD_API_KEY`, `SEEDR_API_KEY` |
| Usenet and Newznab | Native NNTP providers, Newznab indexers, EasyNews, StremThru Usenet routes | `USENET_*`, `NZB_INDEXER_URL`, `NZB_INDEXER_API_KEY`, `EASYNEWS_USER`, `EASYNEWS_PASSWORD` |
| Metadata and artwork | TMDB, TVDB, Fanart.tv, MDBList, RPDB, Gemini, AniList, Trakt, Simkl, Anime Kitsu/Jikan, Posters+ | Corresponding `*_API_KEY`, `*_TOKEN`, or `*_CLIENT_ID`/`*_CLIENT_SECRET` entries in `.env.example` |
| Subtitles | OpenSubtitles, SubDL, SubSource, Wyzie, plus the SubSense local service | `OPENSUBTITLES_API_KEY`, `SUBDL_API_KEY`, `SUBSOURCE_API_KEY`, `WYZIE_API_KEY` |
| Playback and transport | AIOStreams stream aggregation, StremThru proxy, debrid/Usenet playback and byte-range delivery | Installed profile service credentials and playback configuration |

These are supported/configurable integrations, not a claim that each one is
enabled or present in every installation. AIOStreams aggregation can fan out to
multiple sources and account APIs; an aggregate search cannot provide isolated
per-source latency or guarantee which optional provider was contacted. The
default benchmark therefore makes **zero external provider requests**. No keys
are required for it.

Live provider measurements are intentionally not part of this default
workflow. Prowlarr search can contact every enabled external indexer; a
Torrentio/anime-source request contacts public services; metadata and subtitle
lookups can consume API quota; account/library searches may consume provider
rate limits; and playback can use paid bandwidth or account capacity. Do not
paste credentials into chat or reports. Keep them in the ignored local `.env`
or the existing provider configuration in the setup portal.

Before adding or running any live provider case, identify the exact enabled
sources and the single request each case would make, review that provider's
quota/cost terms, and obtain explicit approval. Never run concurrency, retries,
cache-check batches, automatic playback, or ingestion as part of a provider
benchmark. Use synthetic/mock provider fixtures for CI and correctness tests.

## Existing focused benchmarks

- `tests/benchmark_zilean.py` runs a disposable synthetic query-only Zilean
  benchmark with bounded fixtures and no external network.
- `tests/benchmark_zilean_ingestion.py` measures synthetic ingestion in
  isolated disposable Compose stacks. Its `--disk-playback` mode is not a
  provider playback benchmark.
- `tests/benchmark_pathways.py` and `tests/benchmark_external_sources.mjs`
  include live provider/source requests. They are not invoked by the safe
  `benchmark` command; review their target and quota implications before using
  them.

The new report records observations from the actual installation. It does not
include assumed baseline numbers, tuning recommendations, or claims that a
single snapshot represents peak load.
