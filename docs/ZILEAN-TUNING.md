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

The default CPU quota is 1.0 CPU, shared across all Zilean threads. This is not core
pinning or a guarantee of evenly distributed utilization. Database work runs in
shared PostgreSQL and is outside Zilean's CPU quota. Measure both services and disk
pressure when investigating playback stalls.

Defaults are batch size 5000, workstation GC (`ZILEAN_GC_SERVER=0`), and daily
04:00 UTC scraping. Existing explicit settings take precedence. To restore the
previous tuning, set `ZILEAN_GC_SERVER=1` and `ZILEAN_BATCH_SIZE=500`. A later or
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

This initial comparison identified the combined setting for further testing. The fixture
is small, all incoming titles are identical (favorable to caching), the host is
shared, PostgreSQL also has a 0.5-CPU quota, and helper processes add overhead.
It does not exercise full DMM downloads, a multi-million-row IMDb database, or
video decoding. These measurements do not prove that the server's playback lag
is fixed. Start by preventing maintenance overlap and preserving search while
updates are paused; evaluate GC0/batch1000 against representative data afterward.

### Diverse-title follow-up

Run the same harness with `--focused --imdb-rows 250000 --title-count 100
--repeats 2`. Fixture version 3 uses 100 readable two-word titles, ten releases
per title, and varied years. Each parsing batch sees all titles. An earlier
random-letter fixture was rejected because the release parser interpreted two
names as tags; its timings are excluded.

| Settings | Import wall time | Sampled peak container memory | Search p95 |
| --- | --- | --- | --- |
| GC1, batch500, first pass | 28.44 s | 416.4 MiB | 99.52 ms |
| GC0, batch1000, first pass | 24.94 s | 293.4 MiB | 99.43 ms |
| GC0, batch1000, reversed pass | 24.48 s | 294.0 MiB | 98.26 ms |
| GC1, batch500, reversed pass | 26.76 s | 438.7 MiB | 96.98 ms |

All four cases retained the 1,000 seed records, imported 1,000 unique new hashes
with their exact expected IMDb IDs, and passed concurrent search assertions.
The combined settings averaged about 10% shorter import time and 31% lower
sampled memory here, without a meaningful search-latency improvement. This
comparison cannot attribute the gain to GC or batch size individually. Memory
includes the probe and fixture server; it is sampled, not a true peak measurement.

Following this earlier comparison, the defaults were changed to `ZILEAN_GC_SERVER=0` and
`ZILEAN_BATCH_SIZE=1000`, keeping the CPU quota unchanged. The later matrix below
supports the current batch5000 default. That earlier comparison did not test a
full-scale dataset, ambiguous real release
names, disk-backed PostgreSQL or concurrent playback; the next section covers the
bounded disk/playback follow-up.

### Disk-backed ingestion during native playback — November 29

The follow-up uses `--disk-playback --focused --imdb-rows 250000 --title-count 100
--repeats 1`. PostgreSQL and a 180-second generated video use disposable Docker
named volumes rather than tmpfs. Chromium signs into the native AIOStreams player
and decodes frames before the importer starts. A rate-limited fixture server keeps
delivering video bytes throughout ingestion; the test verifies ongoing delivery.

| Settings | Import | Search p95 | Sampled Zilean memory | Playback observed | Stalls / dropped frames |
| --- | --- | --- | --- | --- | --- |
| GC1 / batch500 | 26.71 s | 99.41 ms | 439.4 MiB | 28.46 s, 682 frames | 0 / 0 |
| GC0 / batch1000 | 23.73 s | 97.32 ms | 294.0 MiB | 25.46 s, 610 frames | 0 / 0 |

Both cases imported all 1,000 new hashes with their expected IMDb IDs and retained
all 1,000 seed records. Playback advanced at real time with no media errors,
pauses, loops or low-ready-state samples. First decode took 737/718 ms; the server
delivered 4,481,024/4,005,888 bytes during the respective import windows. PostgreSQL
cgroup I/O counters confirmed disk writes during ingestion. Test resources were removed.

This is one pair of runs, a synthetic 360p ~1 Mbps VP8 stream, warm host page cache,
and Docker Desktop's Linux storage. It does not reproduce the server's NVMe/ZFS,
high-bitrate 4K, external provider delivery, full DMM imports, or sustained hours of
indexing. The fixture resolves through AIOStreams but media delivery is direct
from the local fixture, not through the built-in streaming proxy. No server settings
or live data were changed. These results support the existing defaults without
establishing that server playback lag is fixed.

The playback fixture reuses cached images built by `compose.acceptance.yml` with
project `aio-fresh-install` (including its browser profile). The runner disables
building/pulling during measurement and records the exact runtime image IDs.

### Stock batch size versus CPU allowance — November 29

Run `--cpu-matrix --imdb-rows 250000 --title-count 100 --repeats 1` to compare
1,000/5,000-item batches at 0.5/4-CPU quotas. This fixture imports 10,000 new hashes
so the batch sizes perform ten and two parsing batches respectively. GC0, the
two-processor hint, default matching workers and PostgreSQL's 0.5-CPU quota are
held constant. The database uses disposable disk volumes. CPU quotas are verified
from the running cgroup; four CPUs is an allowance, not guaranteed utilization.

| Batch | CPU limit | Import time | Average Zilean CPU | Sampled memory | Search p95 |
| --- | --- | --- | --- | --- | --- |
| 1,000 | 0.5 | 98.35 s | 49.4% | 349.4 MiB | 92.3 ms |
| 5,000 | 0.5 | 54.00 s | 47.9% | 331.6 MiB | 91.3 ms |
| 1,000 | 4 | 32.13 s | 144.8% | 345.0 MiB | 29.3 ms |
| 5,000 | 4 | 19.63 s | 122.7% | 351.0 MiB | 30.0 ms |

All four cases verified 10,000 exact new hash-to-IMDb matches, retained the 1,000
seed records, and completed concurrent searches without errors. CPU averages are
cgroup CPU-time deltas divided by import wall time and include helper/probe work.
PostgreSQL averaged 12–21% CPU in the first three cases; its quota and the matching
worker settings can limit scaling, so the four-CPU results are not maximum-throughput
claims. A single run per case is exploratory, though the differences here are large.

Following user approval, GC0/batch5000 with the existing 0.5-CPU cap is now the
production default: 45% shorter fixture imports without raising the CPU allowance. This
test supports the approved batch-size change. It uses 100 synthetic titles and already
loaded IMDb metadata, excludes initial metadata downloads, does not play video,
and cannot predict the duration of an entire real DMM import. No live data changed.

Existing explicit `ZILEAN_BATCH_SIZE=1000` overrides still take precedence. Change
that value to `5000` (or remove it to use the default) when updating/recreating the
stack. GC remains 0 and the total CPU quota remains 0.5.

### Intermediate CPU allowances — November 29

`--middle-cpus --imdb-rows 250000 --title-count 100 --repeats 1` repeats the same
10,000-release disk-backed fixture at batch5000/GC0 with 1-CPU and 2-CPU limits.
Both cases verified all exact new matches, seed preservation and concurrent search
correctness; test containers were removed afterward.

| CPU limit | Import time | Average Zilean CPU | Sampled memory | Search p95 |
| --- | --- | --- | --- | --- |
| 0.5 (prior run) | 54.00 s | 47.9% | 331.6 MiB | 91.3 ms |
| 1 | 27.00 s | 90.3% | 336.3 MiB | 66.6 ms |
| 2 | 21.57 s | 120.5% | 336.7 MiB | 40.4 ms |
| 4 (prior run) | 19.63 s | 122.7% | 351.0 MiB | 30.0 ms |

One CPU is a useful optional speed/load compromise on this fixture: half the
half-core import time without allowing multi-core-equivalent sustained CPU use.
Two CPUs approaches the four-CPU result, although small differences need repeats
before treating them as reliable. These are separate single runs on a shared host;
fan noise and real-server playback were not measured. At the time of these tests,
the default remained at 0.5 CPU.


### Default CPU allowance — November 30

The default total CPU quota is now `ZILEAN_CPU_LIMIT=1.0` in both source and
manager Compose deployments. This selects the measured one-CPU compromise:
27.00 seconds for the isolated import fixture versus 54.00 seconds at 0.5 CPU.
Batch size remains 5000 and workstation GC remains enabled. This does not pin
execution to one physical core or guarantee smooth per-core utilization; Docker
can schedule threads across available cores within the total CPU-time budget.
PostgreSQL activity is outside this quota.

Existing explicit overrides, including `ZILEAN_CPU_LIMIT=0.5`, remain unchanged.
To adopt the new allowance on an existing installation, change that saved value
to `1.0`, or remove it to use the default, then recreate Zilean. The appliance
continues forwarding an empty value when no override is supplied, preserving its
saved settings. These source changes alone do not alter running containers.
