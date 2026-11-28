"""Replay recovered P0 in a new run directory without changing reference files."""
from pathlib import Path
import csv, hashlib, json, platform, shutil, sqlite3, subprocess, sys
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[1]
ref=ROOT/'p0_reference'
run=ROOT/'runs'/('p0_local_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
run.mkdir(parents=True,exist_ok=False)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
sources={name:sha(ref/name) for name in ('prototype.py','truth.sql')}
for name in sources:shutil.copy2(ref/name,run/name)
cmd=[sys.executable,'-B','-X','utf8',str(run/'prototype.py')]
r=subprocess.run(cmd,cwd=run,capture_output=True,text=True,encoding='utf-8')
(run/'stdout.log').write_text(r.stdout,encoding='utf-8')
(run/'stderr.log').write_text(r.stderr,encoding='utf-8')
rows=list(csv.DictReader((run/'correctness.csv').open(encoding='utf-8'))) if (run/'correctness.csv').exists() else []
bench=list(csv.DictReader((run/'benchmark.csv').open(encoding='utf-8'))) if (run/'benchmark.csv').exists() else []
check={'exit_code':r.returncode,'correctness_rows':len(rows),'mismatches':sum(v['match']!='True' for v in rows),'benchmark_rows':len(bench)}
check['pass']=r.returncode==0 and len(rows)==111 and check['mismatches']==0 and len(bench)==20
manifest={'run_dir':str(run),'created_utc':datetime.now(timezone.utc).isoformat(),'python':sys.version,'executable':sys.executable,'platform':platform.platform(),'sqlite':sqlite3.sqlite_version,'command':cmd,'source_sha256':sources,'verification':check,'origin':'New Windows replay from source restored via cloud conversation. Not original cloud CSVs.','limitations':'Synthetic stdlib P0; weak baseline, fixed method order, no persistent IVM or real data; timings are not publication results.'}
manifest['outputs']={p.name:{'bytes':p.stat().st_size,'sha256':sha(p)} for p in run.iterdir() if p.is_file()}
(run/'run_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
print(json.dumps(manifest,indent=2,ensure_ascii=False))
sys.exit(0 if check['pass'] else 1)
