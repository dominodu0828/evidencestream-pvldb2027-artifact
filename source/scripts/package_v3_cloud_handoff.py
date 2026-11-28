"""Freeze the current V3 work and inputs for the existing authorized Cloud task."""
import base64
import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
OUT=ROOT/'runs'/('v3_cloud_handoff_'+stamp)
OUT.mkdir(parents=True,exist_ok=False)
files=set()
for directory,patterns in [('src',['*.py','*.sql']),('tests',['*.py']),('experiments',['*v3*','*V3*'])]:
    for pattern in patterns:
        files.update(p for p in (ROOT/directory).glob(pattern) if p.is_file())
for name in ['STATUS.md','SEMANTICS_V1.md','B2_ADAPTER_CONTRACT.md','GO_NO_GO.md','10_B2成本对齐与规模实验方案_20261124.md','11_ZCode_下一轮执行单_20261124.md','12_剩余实验盘点_20261125.md','requirements-v3.in','requirements-v3-linux-x86_64.lock','data_manifest.json','experiments/bench_child_v2.py','experiments/run_matrix_v2.py','experiments/BENCH_PROTOCOL_V2.md','experiments/b2_runtime.py','experiments/workloads.py','scripts/check_v3_environment.py','scripts/audit_plan_structure_v3.py','scripts/plan_b2_alignment_scale_v3.py','raw_archives/06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md','raw_archives/09_PERCENTILE_FIX_AND_MANUSCRIPT_RECEIPT_20261124.json']:
    files.add(ROOT/name)
for directory in ['experiments/plans/b2_alignment_scale_v3_20261124_r2','experiments/b2_fixtures_v1','experiments/bench_workloads_v1','experiments/bench_workloads_v2_fix1_20261121_233227_178949']:
    files.update(p for p in (ROOT/directory).rglob('*') if p.is_file() and p.suffix in ('.json','.csv','.md','.jsonl'))
pointer=json.loads((ROOT/'data_manifest.json').read_bytes())
data_manifest=Path(pointer['manifest_path'])
files.update([data_manifest,data_manifest.parent/'pixels.csv'])
blobs={p.relative_to(ROOT).as_posix():p.read_bytes() for p in sorted(files)}
sha=lambda b:hashlib.sha256(b).hexdigest()
manifest={'schema':'V3_CLOUD_HANDOFF_V1','created_utc':datetime.now(timezone.utc).isoformat(),'scope':'Current partial V3 implementation plus fixed inputs; no evidence of real V3 integration or timing yet','cloud_thread_id':'6b0451c0-efac-83ec-be67-47117900309d','gate':'HOLD_FOR_B2_OR_EVIDENCE','files':{n:{'bytes':len(b),'sha256':sha(b)} for n,b in blobs.items()}}
blobs['HANDOFF_MANIFEST.json']=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8')
path=OUT/'evidencestream-v3-source-handoff.zip'
with zipfile.ZipFile(path,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for n,b in blobs.items():z.writestr(n,b)
with zipfile.ZipFile(path) as z:
    assert z.testzip() is None
    for n,b in blobs.items(): assert z.read(n)==b
for p in files: assert p.read_bytes()==blobs[p.relative_to(ROOT).as_posix()],p
data=path.read_bytes();encoded=base64.b64encode(data).decode();size=16000
chunks=[encoded[i:i+size] for i in range(0,len(encoded),size)]
for i,c in enumerate(chunks,1):(OUT/f'chunk_{i:02}.txt').write_text(c,encoding='ascii')
receipt={'status':'FROZEN_PENDING_CLOUD_RECEIPT','directory':str(OUT),'archive':str(path),'bytes':len(data),'sha256':sha(data),'content_files':len(manifest['files']),'base64_chunks':len(chunks),'base64_chunk_chars':size,'chunks':{f'chunk_{i:02}.txt':{'chars':len(c),'sha256':sha(c.encode())} for i,c in enumerate(chunks,1)}}
(OUT/'handoff_receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(receipt,ensure_ascii=False))
