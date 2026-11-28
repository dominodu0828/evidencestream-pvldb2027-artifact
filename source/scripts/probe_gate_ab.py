"""Read-only environment/source probes; every invocation creates a fresh evidence run."""
import datetime, hashlib, json, pathlib, platform, shutil, sqlite3, subprocess, sys, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs' / ('gate_ab_probe_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
def dump(name, obj):
    (RUN / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
def command(args):
    try:
        p = subprocess.run(args, capture_output=True, timeout=20)
        def decode(b):
            return b.decode('utf-16-le' if b.count(b'\0') > len(b)//8 else 'utf-8', errors='replace')
        return dict(command=args, exit_code=p.returncode, stdout=decode(p.stdout), stderr=decode(p.stderr))
    except Exception as e:
        return dict(command=args, exit_code=None, error=str(e))
dump('environment.json', dict(python=sys.version, sqlite=sqlite3.sqlite_version, platform=platform.platform(),
    executables={x:shutil.which(x) for x in ['python','docker','wsl','cargo','java','psql']},
    probes=[command(['wsl','--status']),command(['wsl','--list']),command(['docker','version']),
            command(['git','-C',str(ROOT),'status','--short'])]))
integrity=[]
for item in json.loads((ROOT/'sources/MIGRATION_MANIFEST.json').read_text(encoding='utf-8-sig'))['members']:
    p=pathlib.Path(item['local_path']); h=hashlib.sha256(p.read_bytes()).hexdigest()
    integrity.append(dict(path=str(p),sha256=h,match=h==item['sha256']))
dump('p0_integrity.json',integrity)
urls={
 'feldera_docker':'https://docs.feldera.com/get-started/docker/',
 'pathway_install':'https://pathway.com/developers/user-guide/introduction/installation/',
 'hls_qa':'https://hls.gsfc.nasa.gov/data-products/quality-assessment/',
 'hls_products':'https://hls.gsfc.nasa.gov/data-products/',
 'hls_collection':'https://planetarycomputer.microsoft.com/api/stac/v1/collections/hls2-l30',
 'hls_search':'https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=hls2-l30&bbox=-94,40,-93,41&datetime=2024-06-01T00:00:00Z/2024-06-30T23:59:59Z&limit=1',
 'local_feldera':'http://127.0.0.1:8080/v0/config',
}
records=[]
for name,url in urls.items():
    rec=dict(name=name,url=url,retrieved_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
    try:
        with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'EvidenceStream-research/1.0'}),timeout=25) as r:
            b=r.read(4_000_000); (RUN/(name+'.raw')).write_bytes(b)
            rec.update(status=r.status,bytes=len(b),sha256=hashlib.sha256(b).hexdigest(),final_url=r.url)
    except Exception as e: rec['error']=str(e)
    records.append(rec); dump('source_requests.json',records)
dump('run_manifest.json',dict(command=[sys.executable,*sys.argv],exit_code=0,run=str(RUN)))
print(RUN)
print(json.dumps(records,ensure_ascii=False))
