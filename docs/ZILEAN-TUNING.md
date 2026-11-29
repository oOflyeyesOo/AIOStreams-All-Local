# Zilean background updates and playback

Keep searches enabled while pausing automatic imports with:

```dotenv
ENABLE_DMM=true
ZILEAN_ENABLE_SCRAPING=false
```

Apply/recreate the Zilean service after changing these settings. Existing indexed
results remain searchable; newly shared releases will not be imported while paused.
This switch controls automatic imports, not every manually initiated scraper action.
An import already running is not dynamically cancelled by editing a setting.

When the explicit scraping setting is absent, the existing `ENABLE_DMM` value
continues to control automatic imports. This preserves installations that previously
disabled DMM. The appliance Compose file forwards explicit tuning overrides; empty
overrides preserve values already saved inside the appliance.

## Choosing settings

The default CPU quota is 0.5 CPU, shared across all Zilean threads. This is not core
pinning or a guarantee of evenly distributed utilization. Database work runs in
shared PostgreSQL and is outside Zilean's CPU quota. Measure both services and disk
pressure when investigating playback stalls.

Keep the current defaults until an ingestion test establishes a benefit for your
data: batch size 500, server GC (`ZILEAN_GC_SERVER=1`), daily 04:00 UTC scraping.
`ZILEAN_GC_SERVER=0` enables workstation GC for controlled comparisons. A later or
weekly schedule changes when/how often imports run, not their instantaneous load.

The stack's default Lumiere rebuild window is 03:00–05:00. If both importers are
enabled, consider `ZILEAN_SCRAPE_SCHEDULE=0 6 * * *` to start Zilean outside that
window. Coravel's cron schedule uses UTC in this Zilean version; setting `TZ`
alone does not change it. A long-running previous job can still overlap, so check
actual completion times. This is an explicit override, not a silent schedule change.

The examined Zilean 3.5.0 image identifies source revision
`ee5cbb7e41de282d8dd87f5a27e667a74370b196`. Its scraper loads and disposes IMDb
matching data per parsing batch. The Lucene implementation builds an in-memory
index for that operation. Smaller batches can therefore increase repeated setup
work; Lucene is not automatically faster. Verify version and result correctness
when comparing either option.

## Evidence and limits

The November 28 review found Gemini's two commits on the local
`feat/zilean-controls-and-benchmark` branch, ending at `d833a90`. Those commits
contain configuration/UI changes and regression tests, but not the ingestion
benchmark harness or raw measurements described in the handoff. The reported
50,000-IMDb-row experiment suggests GC0 and batch1000 are candidates, not a
verified universal optimum. Its individual-setting runs also do not establish the
performance of the combined settings.

Use disposable databases and synthetic credentials for tests. Record the exact
image, dataset, cold/warm state, repeated-run order, result correctness, search
latency, ingestion completion time, CPU throttling, memory and PostgreSQL activity.
Measure actual playback stalls in a separate concurrent playback test. An idle
HTTP health check or search timing does not establish playback safety during imports.

### Reproducible query-only check

Run `python tests/benchmark_zilean.py --output ../zilean-query-report.json` with
Docker available. It creates a uniquely named isolated Compose project with no
public ports or external network, seeds synthetic records, runs GC1/GC0/GC0/GC1
against fresh databases, and removes its containers and volumes afterward.

The November 28 run verified 200 expected results per request (the endpoint's
default cap), with 40 warm requests per case. Warm p95 was 86.21/88.22/92.13/90.06
ms respectively. This small shared-host test shows no consistent GC winner.
The counters include the Python probe inside Zilean's container, exclude
PostgreSQL, and are not peak-memory measurements. It does not test ingestion or
actual media playback, and the selected GC setting is not runtime-mode telemetry.

### Bounded ingestion comparison

`python tests/benchmark_zilean_ingestion.py --output ../zilean-ingestion-report.json`
imports 1,000 synthetic releases through the actual generic scraper with 50,000
IMDb rows and 1,000 pre-existing searchable releases. Two passes reverse the case
order; each case gets a fresh database. All eight November 28 cases verified the
expected 2,000 total records, 1,000 correct new IMDb matches, and successful
concurrent searches returning the expected 200 results.

| Requested settings | Import wall time, two runs | Concurrent search p95, two runs |
| --- | --- | --- |
| GC1, batch500 | 19.97 / 18.03 s | 99.91 / 99.09 ms |
| GC0, batch500 | 18.82 / 18.24 s | 99.33 / 98.05 ms |
| GC1, batch1000 | 18.44 / 18.01 s | 97.85 / 93.70 ms |
| GC0, batch1000 | 16.45 / 17.35 s | 97.95 / 97.25 ms |

The combined setting is a promising optional trial, not a new default. The fixture
is small, all incoming titles are identical (favorable to caching), the host is
shared, PostgreSQL also has a 0.5-CPU quota, and helper processes add overhead.
It does not exercise full DMM downloads, a multi-million-row IMDb database, or
video decoding. These measurements do not prove that the server's playback lag
is fixed. Start by preventing maintenance overlap and preserving search while
updates are paused; evaluate GC0/batch1000 against representative data afterward.
