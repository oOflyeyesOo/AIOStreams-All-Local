# Zilean background indexing

Zilean can serve its existing DMM hash cache while automatic background imports
are paused. In `.env`, use:

```dotenv
ENABLE_DMM=true
ZILEAN_ENABLE_SCRAPING=false
```

Recreate Zilean for the setting to take effect. Existing indexed results remain
searchable; pausing automatic imports does not delete the database. It may not
cancel an import already in progress.

## Current Compose defaults

The source and manager Compose files currently default to:

- `ZILEAN_CPU_LIMIT=1.0` — total CPU quota, not CPU pinning
- `ZILEAN_CPU_SHARES=256` — low-priority scheduling so Zilean yields CPU when streaming is busy
- `ZILEAN_MEM_LIMIT=3072m` — max RAM limit (also adjustable via **Tools → Stack tuning** RAM presets)
- `ZILEAN_THREADS=2` — .NET processor-count hint
- `ZILEAN_BATCH_SIZE=5000`
- `ZILEAN_GC_SERVER=0` — workstation GC default
- `ZILEAN_USE_LUCENE=false`
- `ZILEAN_ENABLE_SCRAPING` — follows `ENABLE_DMM` unless explicitly overridden
- `ZILEAN_SCRAPE_SCHEDULE=0 6 * * *` — daily off-peak sync schedule (UTC)

Existing explicit values in `.env` take precedence. Change only one setting at a
time, recreate Zilean, and compare actual import time and resource use on your
own host before keeping a change. PostgreSQL activity is outside Zilean's CPU
quota, and a health check or search latency alone does not measure playback
impact.

For safe local test methods, see [Benchmarking](BENCHMARKING.md).
