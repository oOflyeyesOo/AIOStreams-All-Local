"""Disposable query-only Zilean GC comparison; never a DMM ingestion benchmark.

Run from the repository: python tests/benchmark_zilean.py --output report.json
Requires Docker Compose and the cached images. No API keys, public ports, external
network, production data, or live stack modifications. Each variant starts with a
fresh synthetic database. Startup/migration is excluded from request timings.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]
IMDB = "tt9999999"
ROWS = 1000


def seed_sql(columns, rows=ROWS):
    """Build a fixture for the image's schema, failing on unknown required types."""
    if not 1 <= rows <= 10000:
        raise ValueError("Fixture must contain 1..10000 rows")
    values = {
        "InfoHash": "lpad(to_hex(n), 40, '0')",
        "ImdbId": "'tt9999999'", "Category": "'movie'",
        "RawTitle": "'Synthetic Benchmark 2026 1080p ' || n",
        "ParsedTitle": "'Synthetic Benchmark'",
        "CleanedParsedTitle": "'synthetic benchmark'",
        "NormalizedTitle": "'synthetic benchmark'",
        "Year": "2026", "Resolution": "'1080p'", "Size": "'1024'",
    }
    names, expressions = [], []
    defaults = {"boolean": "false", "text": "''", "integer": "0",
                "bigint": "0", "timestamp with time zone": "now()"}
    for name, datatype, udt, nullable, default in columns:
        if name in values:
            value = values[name]
        elif default:
            continue
        elif nullable == "YES":
            value = "NULL"
        elif datatype == "ARRAY" and udt in ("_int4", "_text"):
            value = "'{}'::" + ("integer[]" if udt == "_int4" else "text[]")
        elif datatype in defaults:
            value = defaults[datatype]
        else:
            raise ValueError(f"Unknown required fixture column: {name}/{datatype}")
        names.append('"' + name.replace('"', '""') + '"')
        expressions.append(value)
    required = {'"InfoHash"', '"ImdbId"', '"RawTitle"'}
    if not required.issubset(names):
        raise ValueError("Unexpected torrent schema")
    return ('INSERT INTO "ImdbFiles" ("ImdbId","Category","Title","Adult","Year") '
            "VALUES ('tt9999999','movie','Synthetic Benchmark',false,2026);\n"
            f'INSERT INTO "Torrents" ({",".join(names)}) SELECT '
            f'{",".join(expressions)} FROM generate_series(1,{rows}) AS n;\n'
            'ANALYZE "Torrents";')


PROBE = r'''
import json, time, urllib.request, pathlib, math
def counters():
    result = {}
    for name in ('cpu.stat','memory.current','memory.events','io.stat','cpu.pressure','io.pressure'):
        p = pathlib.Path('/sys/fs/cgroup') / name
        if p.exists(): result[name] = p.read_text()
    return result
before = counters()
times = []
counts = []
for i in range(41):
    start = time.perf_counter()
    with urllib.request.urlopen('http://localhost:8181/dmm/filtered?imdbId=tt9999999', timeout=10) as response:
        data = json.load(response)
    elapsed = (time.perf_counter() - start) * 1000
    assert isinstance(data, list) and len(data) == 200, 'Expected the default 200-result limit; HTTP 200 is insufficient'
    assert all(item.get('imdb_id') == 'tt9999999' for item in data), 'Wrong IMDb results'
    hashes = [item.get('info_hash', item.get('infoHash')) for item in data]
    assert all(isinstance(h, str) and len(h) == 40 and 1 <= int(h,16) <= 1000 for h in hashes), 'Incorrect fixture hashes'
    assert len(hashes) == len(set(hashes)), 'Duplicate fixture hashes'
    counts.append(len(data))
    times.append(elapsed)
assert len(set(counts)) == 1, 'Unstable result count'
warm = sorted(times[1:])
print(json.dumps({'first_request_ms': times[0], 'warm_requests':len(warm),
    'p50_ms': warm[math.ceil(len(warm)*.5)-1], 'p95_ms':warm[math.ceil(len(warm)*.95)-1],
    'max_ms':max(warm), 'result_count':counts[0], 'before':before, 'after':counters()}))
'''


def run(output):
    project = "aio-zilean-bench-" + uuid.uuid4().hex[:10]
    base = ["docker", "compose", "--env-file", os.devnull, "-p", project,
            "-f", str(ROOT / "compose.zilean-bench.yml")]
    report = {"scope": "synthetic query-only; no ingestion or playback workload",
              "limitations": "Query-only shared-host test. Counters include the Python probe in Zilean, exclude PostgreSQL and do not measure peak RAM. Requested GC mode is not runtime-confirmed. Does not establish optimal batch size, Lucene, or server-scale GC.",
              "fixture_rows": ROWS, "runs": []}
    env = dict(os.environ)

    def command(args, text=None, timeout=150):
        p = subprocess.run(base + args, input=text, text=True, capture_output=True,
                           cwd=ROOT, env=env, timeout=timeout)
        if p.returncode:
            # Only this fixture's commands are run; no live environment/log dump.
            raise RuntimeError(f"Benchmark command failed ({args[0]}): {p.stderr[-1500:]}")
        return p.stdout

    try:
        # Alternating order reduces one-sided warm-host bias; separate fresh DBs.
        for gc in (1, 0, 0, 1):
            env["BENCH_GC_SERVER"] = str(gc)
            command(["up", "-d", "--pull", "never", "--wait", "--wait-timeout", "100"])
            try:
                schema = command(["exec", "-T", "database", "psql", "-U", "postgres", "-d", "zilean", "-At", "-F", "|", "-c",
                    "SELECT column_name,data_type,udt_name,is_nullable,coalesce(column_default,'') "
                    "FROM information_schema.columns WHERE table_name='Torrents' ORDER BY ordinal_position"])
                sql = seed_sql([line.split("|", 4) for line in schema.splitlines()])
                command(["exec", "-T", "database", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "zilean"], text=sql)
                metrics = json.loads(command(["exec", "-T", "zilean", "python3", "-c", PROBE]))
                metrics["gc_server_requested"] = gc
                metrics["images"] = json.loads(command(["images", "--format", "json"]))
                report["runs"].append(metrics)
            finally:
                command(["down", "--volumes", "--remove-orphans"])
    finally:
        # Idempotent and project-specific, including failed startup paths.
        try:
            command(["down", "--volumes", "--remove-orphans"])
        finally:
            Path(output).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Report path outside release files")
    args = parser.parse_args()
    print(json.dumps(run(args.output), indent=2))
