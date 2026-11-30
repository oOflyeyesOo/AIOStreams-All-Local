"""Bounded generic-ingestion fixture, never a production/full-DMM benchmark.

No host ports or external network. Seeds configurable synthetic IMDb rows plus 1k
searchable rows, then ingests 1k new releases through the real parser/matcher.
Use --focused --imdb-rows 250000 --title-count 100 for the diverse comparison.
Run with --output outside the repository. Each case uses a fresh database.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

from benchmark_zilean import seed_sql

ROOT = Path(__file__).resolve().parents[1]
ADJECTIVES = ('Amber', 'Azure', 'Crimson', 'Golden', 'Hidden', 'Quiet', 'Silver', 'Velvet', 'Wandering', 'Winter')
NOUNS = ('Forest', 'River', 'Mountain', 'Lantern', 'Meadow', 'Garden', 'Harbor', 'Orchard', 'Valley', 'Willow')
PROBE = r'''
import json,time,urllib.request,pathlib,math
samples=[]; errors=[]; memory=[]
start=time.monotonic()
while not pathlib.Path('/tmp/import-done').exists() and time.monotonic()-start<240:
    t=time.perf_counter()
    try:
        with urllib.request.urlopen('http://localhost:8181/dmm/filtered?imdbId=tt9999999',timeout=10) as r: data=json.load(r)
        assert len(data)==200 and all(1<=int(x.get('info_hash',x.get('infoHash')),16)<=1000 for x in data)
        assert all(x.get('imdb_id',x.get('imdbId'))=='tt9999999' for x in data)
        samples.append((time.perf_counter()-t)*1000)
    except Exception as e: errors.append(type(e).__name__)
    memory.append(int(pathlib.Path('/sys/fs/cgroup/memory.current').read_text()))
    time.sleep(.1)
s=sorted(samples)
print(json.dumps({'queries':len(s),'errors':errors,'p50_ms':s[math.ceil(len(s)*.5)-1] if s else None,'p95_ms':s[math.ceil(len(s)*.95)-1] if s else None,'max_ms':max(s) if s else None,'peak_sampled_memory_bytes':max(memory) if memory else None}))
'''


def fixture_title(number):
    return ADJECTIVES[(number - 1) // 10] + ' ' + NOUNS[(number - 1) % 10]


def fixture_items(title_count, rows=1000):
    if not 1 <= title_count <= 100:
        raise ValueError('title_count must be 1..100')
    if not 1000 <= rows <= 10000:
        raise ValueError('ingestion rows must be 1000..10000')
    return [{'name': f"{fixture_title(1 + i % title_count).replace(' ', '.')}.{1980 + (1 + i % title_count) % 40}.1080p.WEB-DL.x264-Fixture",
             'size': 1073741824, 'hash': format(10001 + i, '040x')} for i in range(rows)]


def run(output, repeats=2, imdb_rows=50000, title_count=1, focused=False, playback=False, cpu_matrix=False, middle_cpus=False):
    if middle_cpus: cpu_matrix = True
    if not 1000 <= imdb_rows <= 500000 or not 1 <= repeats <= 3:
        raise ValueError('Fixture size/repeats out of bounds')
    if cpu_matrix and playback:
        raise ValueError('CPU matrix is ingestion-only; do not combine with playback')
    ingestion_rows = 10000 if cpu_matrix else 1000
    items = fixture_items(title_count, ingestion_rows)
    project = 'aio-zilean-ingestion-' + uuid.uuid4().hex[:8]
    compose = 'compose.zilean-playback-bench.yml' if playback else 'compose.zilean-ingestion-bench.yml'
    if cpu_matrix: compose = 'compose.zilean-cpu-bench.yml'
    base = ['docker','compose','--env-file',os.devnull,'-p',project,'-f',str(ROOT/compose)]
    env=dict(os.environ)
    report={'scope':'synthetic generic ingestion, not full DMM/IMDb or playback',
            'limitations':'Synthetic titles; not representative real-world ambiguity or full IMDb size. Shared host; memory includes fixture HTTP server and probe. Combined comparison cannot isolate GC from batch effects.',
            'fixture_version':3,'imdb_rows':imdb_rows,'title_count':title_count,'seed_rows':1000,'ingestion_rows':ingestion_rows,'runs':[]}
    report['storage'] = 'Docker named volume; host page cache remains enabled' if playback or cpu_matrix else 'tmpfs'
    if cpu_matrix:
        report['controlled_settings'] = {'gc_server':0,'processor_hint':2,'postgres_cpu_limit':0.5,'matching_workers':'image default (2)'}
    report['native_playback'] = playback
    if playback:
        report['scope'] = 'Synthetic generic ingestion during native AIOStreams playback, disk-backed PostgreSQL; not full DMM or remote-provider streaming'
    probe = None
    player = None
    def cmd(args, data=None, timeout=150):
        r=subprocess.run(base+args,input=data,text=True,encoding='utf-8',errors='replace',capture_output=True,env=env,timeout=timeout)
        if r.returncode: raise RuntimeError((r.stderr or r.stdout)[-3000:])
        return r.stdout
    def sql(s): return cmd(['exec','-T','database','psql','-U','postgres','-d','zilean','-v','ON_ERROR_STOP=1','-At'],s)
    try:
        for repeat in range(repeats):
            cases=[('baseline',1,500),('workstation',0,500),('batch1000',1,1000),('combined',0,1000)]
            if focused: cases = [cases[0], cases[-1]]
            cases = [(name,gc,batch,0.5) for name,gc,batch in cases]
            if cpu_matrix:
                cases = [(f'batch{batch}-cpu{cpu}',0,batch,cpu) for cpu,batch in ((0.5,1000),(4,5000),(4,1000),(0.5,5000))]
            if middle_cpus:
                cases = [('batch5000-cpu1',0,5000,1), ('batch5000-cpu2',0,5000,2)]
            if repeat%2: cases.reverse()
            for name,gc,batch,cpu in cases:
                env.update(BENCH_GC_SERVER=str(gc),BENCH_BATCH_SIZE=str(batch),BENCH_CPU_LIMIT=str(cpu))
                cmd(['up','-d','--no-build','--pull','never','--wait','--wait-timeout','180'],timeout=210)
                schema=sql("SELECT column_name,data_type,udt_name,is_nullable,coalesce(column_default,'') FROM information_schema.columns WHERE table_name='Torrents' ORDER BY ordinal_position;")
                sql(seed_sql([line.split('|') for line in schema.splitlines()]))
                sql(f'''INSERT INTO "ImdbFiles" ("ImdbId","Category","Title","Adult","Year")
                    SELECT 'tt'||(8000000+n),'movie', CASE WHEN n<=100 THEN
                    (ARRAY[{','.join(repr(x) for x in ADJECTIVES)}])[1+(n-1)/10] || ' ' ||
                    (ARRAY[{','.join(repr(x) for x in NOUNS)}])[1+(n-1)%10]
                    ELSE 'Fixture '||translate(substr(md5(n::text),1,12),'0123456789','ghijklmnop') END,false,1980+n%40
                    FROM generate_series(1,{imdb_rows-1})n;
                    INSERT INTO "ImportMetadata" ("Key","Value") VALUES ('ImdbLastImport',jsonb_build_object('OccuredAt',now(),'EntryCount',{imdb_rows},'Status',2));''')
                setup="import sys; from pathlib import Path; Path('/tmp/fixture.json').write_text(sys.stdin.read())"
                cmd(['exec','-T','zilean','python3','-c',setup], json.dumps(items))
                cmd(['exec','-d','zilean','python3','-m','http.server','8765','--bind','127.0.0.1','--directory','/tmp'])
                if playback:
                    cmd(['exec','-T','portal','python3','/tests/seed_install_fixture.py'])
                    cmd(['restart','aiostreams'])
                    cmd(['up','-d','--no-build','--no-deps','--wait','--wait-timeout','90','aiostreams'])
                    player = subprocess.Popen(base+['run','--rm','--no-deps','browser-check'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',env=env)
                    wait_ready = "import time; from pathlib import Path; end=time.monotonic()+70\nwhile not Path('/coord/ready.json').exists() and not Path('/coord/playback.json').exists() and time.monotonic()<end: time.sleep(.2)\nassert Path('/coord/ready.json').exists(), 'Native playback did not become ready'"
                    cmd(['exec','-T','portal','python3','-c',wait_ready],timeout=80)
                    media_metrics = "import urllib.request,json; print(urllib.request.urlopen('http://media-fixture:8099/metrics').read().decode())"
                    media_before = json.loads(cmd(['exec','-T','portal','python3','-c',media_metrics]))
                before={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/cpu.stat']) for service in ('zilean','database')}
                cpu_max=cmd(['exec','-T','zilean','cat','/sys/fs/cgroup/cpu.max']).strip()
                quota,period=cpu_max.split()
                assert quota != 'max' and abs(int(quota)/int(period)-cpu)<0.001, 'CPU quota mismatch'
                io_before={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/io.stat']) for service in ('zilean','database')}
                ids=cmd(['ps','-q']).splitlines()
                images=subprocess.run(['docker','inspect','--format','{{.Name}} {{.Image}}',*ids],capture_output=True,text=True,encoding='utf-8',check=True).stdout
                probe_code = PROBE.replace('start<240', 'start<660') if cpu_matrix else PROBE
                probe=subprocess.Popen(base+['exec','-T','zilean','python3','-c',probe_code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',env=env)
                started=time.perf_counter()
                try:
                    logs=cmd(['exec','-T','zilean','/app/scraper','generic-sync'],timeout=600 if cpu_matrix else 180)
                finally:
                    cmd(['exec','-T','zilean','touch','/tmp/import-done'])
                elapsed=time.perf_counter()-started
                playback_stats = None
                if playback:
                    cmd(['exec','-T','portal','python3','-c',"from pathlib import Path; Path('/coord/done.json').write_text('{}')"])
                    player_out, player_err = player.communicate(timeout=30)
                    playback_stats = json.loads(cmd(['exec','-T','portal','cat','/coord/playback.json']))
                    media_after = json.loads(cmd(['exec','-T','portal','python3','-c',media_metrics]))
                    playback_stats['bytes_served_during_import'] = media_after['sent_bytes'] - media_before['sent_bytes']
                    assert player.returncode == 0 and playback_stats['passed'], playback_stats
                    assert playback_stats['bytes_served_during_import'] > 524288, 'Insufficient ongoing media delivery'
                    player = None
                probe_out,probe_err=probe.communicate(timeout=20)
                if probe.returncode: raise RuntimeError(probe_err)
                probe = None
                stats=json.loads(probe_out)
                count=int(sql('SELECT count(*) FROM "Torrents";').strip())
                matched=int(sql(f'''SELECT count(*) FROM generate_series(0,{ingestion_rows-1})n JOIN "Torrents" t
                    ON t."InfoHash"=lpad(to_hex(10001+n),40,'0') AND t."ImdbId"='tt'||(8000001+n%{title_count});''').strip())
                seeds=int(sql('''SELECT count(*) FROM generate_series(1,1000)n JOIN "Torrents" t
                    ON t."InfoHash"=lpad(to_hex(n),40,'0') AND t."ImdbId"='tt9999999';''').strip())
                assert count==1000+ingestion_rows,(count,logs[-2000:])
                assert matched==ingestion_rows,(matched,logs[-2000:])
                assert seeds==1000, seeds
                assert stats['queries'] and not stats['errors'],stats
                after={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/cpu.stat']) for service in ('zilean','database')}
                io_after={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/io.stat']) for service in ('zilean','database')}
                report['runs'].append(dict(case=name,repeat=repeat,gc=gc,batch=batch,cpu_limit=cpu,cpu_max=cpu_max,elapsed_seconds=elapsed,total_rows=count,matched_new_rows=matched,search=stats,cpu_before=before,cpu_after=after,io_before=io_before,io_after=io_after,playback=playback_stats,images=images))
                output.write_text(json.dumps(report,indent=2))
                print(json.dumps(report['runs'][-1]),flush=True)
                cmd(['down','--volumes','--remove-orphans'])
    except Exception as error:
        report['failure'] = type(error).__name__
        raise
    finally:
        if player is not None:
            player.kill()
            player.communicate(timeout=10)
        if probe is not None:
            probe.kill()
            probe.communicate(timeout=10)
        try:
            cmd(['down','--volumes','--remove-orphans'])
        except Exception as error:
            report['cleanup_failure'] = type(error).__name__
            if 'failure' not in report: raise
        finally:
            output.write_text(json.dumps(report,indent=2))
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--repeats',type=int,default=2)
    p.add_argument('--imdb-rows',type=int,default=50000)
    p.add_argument('--title-count',type=int,default=1)
    p.add_argument('--focused',action='store_true',help='Compare baseline and combined settings only')
    p.add_argument('--disk-playback',action='store_true',help='Disposable disk-backed database with concurrent native browser playback')
    p.add_argument('--cpu-matrix',action='store_true',help='10k releases: batches1000/5000, CPU quotas0.5/4, GC0, disk-backed PostgreSQL')
    p.add_argument('--middle-cpus',action='store_true',help='10k releases: batch5000, CPU quotas1/2, GC0, disk-backed PostgreSQL')
    args=p.parse_args()
    if not 1<=args.repeats<=3: p.error('repeats must be 1..3')
    run(args.output,args.repeats,args.imdb_rows,args.title_count,args.focused,args.disk_playback,args.cpu_matrix,args.middle_cpus)
