"""Bounded generic-ingestion fixture, never a production/full-DMM benchmark.

No host ports or external network. Seeds 50k synthetic IMDb rows plus 1k searchable
rows, then ingests 1k new synthetic releases through the real parser/matcher.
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
PROBE = r'''
import json,time,urllib.request,pathlib,math
samples=[]; errors=[]; memory=[]
start=time.monotonic()
while not pathlib.Path('/tmp/import-done').exists() and time.monotonic()-start<120:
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


def run(output, repeats=2):
    project = 'aio-zilean-ingestion-' + uuid.uuid4().hex[:8]
    base = ['docker','compose','--env-file',os.devnull,'-p',project,'-f',str(ROOT/'compose.zilean-ingestion-bench.yml')]
    env=dict(os.environ)
    report={'scope':'synthetic generic ingestion, not full DMM/IMDb or playback',
            'limitations':'All new items share one title: cache-friendly matching, not representative diverse releases. Memory includes fixture HTTP server and probe.',
            'imdb_rows':50000,'seed_rows':1000,'ingestion_rows':1000,'runs':[]}
    def cmd(args, data=None, timeout=150):
        r=subprocess.run(base+args,input=data,text=True,encoding='utf-8',errors='replace',capture_output=True,env=env,timeout=timeout)
        if r.returncode: raise RuntimeError((r.stderr or r.stdout)[-3000:])
        return r.stdout
    def sql(s): return cmd(['exec','-T','database','psql','-U','postgres','-d','zilean','-v','ON_ERROR_STOP=1','-At'],s)
    try:
        for repeat in range(repeats):
            cases=[('baseline',1,500),('workstation',0,500),('batch1000',1,1000),('combined',0,1000)]
            if repeat%2: cases.reverse()
            for name,gc,batch in cases:
                env.update(BENCH_GC_SERVER=str(gc),BENCH_BATCH_SIZE=str(batch))
                cmd(['up','-d','--pull','never','--wait','--wait-timeout','100'],timeout=130)
                schema=sql("SELECT column_name,data_type,udt_name,is_nullable,coalesce(column_default,'') FROM information_schema.columns WHERE table_name='Torrents' ORDER BY ordinal_position;")
                sql(seed_sql([line.split('|') for line in schema.splitlines()]))
                sql('INSERT INTO "ImdbFiles" ("ImdbId","Category","Title","Adult","Year") SELECT \'tt\'||(8000000+n),\'movie\',\'Fixture Title \'||n,false,2026 FROM generate_series(1,49999)n; INSERT INTO "ImportMetadata" ("Key","Value") VALUES (\'ImdbLastImport\',jsonb_build_object(\'OccuredAt\',now(),\'EntryCount\',50000,\'Status\',2));')
                setup="import json; from pathlib import Path; Path('/tmp/fixture.json').write_text(json.dumps([{'name':'Fixture.Title.1.2026.1080p.WEB-DL.x264-Fixture','size':1073741824,'hash':format(i,'040x')} for i in range(10001,11001)]))"
                cmd(['exec','-T','zilean','python3','-c',setup])
                cmd(['exec','-d','zilean','python3','-m','http.server','8765','--bind','127.0.0.1','--directory','/tmp'])
                before={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/cpu.stat']) for service in ('zilean','database')}
                ids=cmd(['ps','-q']).splitlines()
                images=subprocess.run(['docker','inspect','--format','{{.Name}} {{.Image}}',*ids],capture_output=True,text=True,encoding='utf-8',check=True).stdout
                probe=subprocess.Popen(base+['exec','-T','zilean','python3','-c',PROBE],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',env=env)
                started=time.perf_counter()
                try:
                    logs=cmd(['exec','-T','zilean','/app/scraper','generic-sync'],timeout=120)
                finally:
                    cmd(['exec','-T','zilean','touch','/tmp/import-done'])
                elapsed=time.perf_counter()-started
                probe_out,probe_err=probe.communicate(timeout=20)
                if probe.returncode: raise RuntimeError(probe_err)
                stats=json.loads(probe_out)
                count=int(sql('SELECT count(*) FROM "Torrents";').strip())
                matched=int(sql('SELECT count(*) FROM "Torrents" WHERE "InfoHash">=lpad(to_hex(10001),40,\'0\') AND "ImdbId"=\'tt8000001\';').strip())
                assert count==2000,(count,logs[-2000:])
                assert matched==1000,(matched,logs[-2000:])
                assert stats['queries'] and not stats['errors'],stats
                after={service:cmd(['exec','-T',service,'cat','/sys/fs/cgroup/cpu.stat']) for service in ('zilean','database')}
                report['runs'].append(dict(case=name,repeat=repeat,gc=gc,batch=batch,elapsed_seconds=elapsed,total_rows=count,matched_new_rows=matched,search=stats,cpu_before=before,cpu_after=after,images=images))
                output.write_text(json.dumps(report,indent=2))
                print(json.dumps(report['runs'][-1]),flush=True)
                cmd(['down','--volumes','--remove-orphans'])
    finally:
        cmd(['down','--volumes','--remove-orphans'])
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--repeats',type=int,default=2)
    args=p.parse_args()
    if not 1<=args.repeats<=3: p.error('repeats must be 1..3')
    run(args.output,args.repeats)
