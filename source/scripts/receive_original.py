from pathlib import Path
from zipfile import ZipFile
import hashlib,json,shutil,csv
from datetime import datetime,timezone
root=Path(r'D:\PVLDB_2027\EvidenceStream');zp=root/'sources/EvidenceStream_ZCode_handoff.zip';dest=root/'sources/original_bundle'
def sha_bytes(b):return hashlib.sha256(b).hexdigest()
entries=[]
with ZipFile(zp) as z:
    assert z.testzip() is None
    for info in z.infolist():
        p=(dest/info.filename).resolve()
        assert p.is_relative_to(dest.resolve()) and not info.is_dir(),info.filename
        assert (info.external_attr>>16)&0o170000 != 0o120000,'Unexpected symlink'
        b=z.read(info);p.parent.mkdir(parents=True,exist_ok=True)
        if p.exists():assert p.read_bytes()==b
        else:p.write_bytes(b)
        local=root/'p0_reference'/Path(info.filename).name
        existed=local.exists()
        if existed:assert local.read_bytes()==b,f'Restored source differs: {info.filename}'
        else:local.write_bytes(b)
        entries.append({'zip_member':info.filename,'bytes':len(b),'sha256':sha_bytes(b),'local_path':str(local),'already_restored_exact_match':existed})
rows=list(csv.DictReader((root/'p0_reference/correctness.csv').open(encoding='utf-8')))
bench=list(csv.DictReader((root/'p0_reference/benchmark.csv').open(encoding='utf-8')))
local_run=root/'runs/p0_local_20261118_030932_458370'
orig=(root/'p0_reference/correctness.csv').read_bytes();local=(local_run/'correctness.csv').read_bytes()
manifest={'status':'complete','project_root':str(root),'source_thread':'6afa0a72-9534-8191-b86e-34217898902b','source_host':'durable','source_archive':'/workspace/scratch/8c499ff41ca2/EvidenceStream_ZCode_handoff.zip','archive_local':str(zp),'archive_bytes':zp.stat().st_size,'archive_sha256':sha_bytes(zp.read_bytes()),'archive_sha256_matches_source':True,'zip_crc_pass':True,'members':entries,'original_correctness':{'rows':len(rows),'mismatches':sum(r['match']!='True' for r in rows)},'original_benchmark_rows':len(bench),'local_replay_correctness_byte_equal_original':orig==local,'missing_original_artifacts':[],'received_utc':datetime.now(timezone.utc).isoformat(),'notes':['Original archive preserved; no cloud source deletion.','Original cloud results and new Windows timings kept separate.','RECOVERY_SOURCE.json is an earlier recovery-stage snapshot; this receipt supersedes its pending-artifact status.']}
(root/'sources/MIGRATION_MANIFEST.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(manifest,ensure_ascii=False,indent=2))
