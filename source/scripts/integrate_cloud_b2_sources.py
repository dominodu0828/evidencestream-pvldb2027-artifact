"""Integrate hash-audited cloud sources after backing up unchanged local originals."""
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT/'runs/codex_cloud_handoff_20261123_144725_169483'
SOURCE = RUN/'optimized_functional_received/source'
BACKUP = RUN/'pre_cloud_source_integration'
assert json.loads((RUN/'final_matrix_local_review.json').read_bytes())['status'] == 'PASSED'
assert json.loads((RUN/'optimized_coverage_local_review.json').read_bytes())['status'] == 'PASSED'
assert not BACKUP.exists()
manifest = json.loads((RUN/'optimized_functional_received/MANIFEST.json').read_bytes())['files']
names = ['src/feldera_adapter.py','src/feldera_program.sql','experiments/b2_runtime.py',
         'experiments/bench_child_v2.py','experiments/run_matrix_v2.py',
         'experiments/BENCH_PROTOCOL_V2.md','tests/verify_frozen_workloads.py']
updates, originals = {}, {}
for name in names:
    raw = (SOURCE/name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == manifest['source/'+name]['sha256']
    updates[name] = raw
# Reconstruct the reviewed Linux path override and require the actual regression hash.
name = 'experiments/workloads.py'
raw = (ROOT/name).read_bytes()
raw = raw.replace(b'import csv,json,random', b'import csv,json,os,random')
raw = raw.replace(b"    d=Path(manifest['manifest_path']).parent",
                  b"    manifest_path=Path(os.environ.get('EVIDENCESTREAM_DATA_MANIFEST_PATH',manifest['manifest_path']))\n"
                  b"    if not manifest_path.is_file(): raise FileNotFoundError(manifest_path)\n"
                  b"    d=manifest_path.parent")
regression = json.loads((RUN/'matrix_source_received/evidence/linux-regression-run_manifest.json').read_bytes())
assert hashlib.sha256(raw).hexdigest() == regression['sources'][name]
updates[name] = raw
with zipfile.ZipFile(RUN/'EvidenceStream_cloud_core.zip') as snapshot:
    for name in updates:
        path = ROOT/name
        if name in snapshot.namelist():
            originals[name] = snapshot.read(name)
            assert path.read_bytes() == originals[name], 'Concurrent change: '+name
        else:
            assert not path.exists(), 'Unexpected existing path: '+name
        if name.endswith('.py'):
            compile(updates[name],str(path),'exec')
BACKUP.mkdir()
for name, raw in originals.items():
    target = BACKUP/name
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(raw)
rows = []
for name, raw in updates.items():
    path = ROOT/name
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(raw)
    assert path.read_bytes() == raw
    rows.append(dict(path=name,before_sha256=hashlib.sha256(originals[name]).hexdigest() if name in originals else None,
                     after_sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw)))
receipt = dict(status='INTEGRATED_HASH_VERIFIED',files=rows,syntax_check='PASSED',
               backup=str(BACKUP),scope='7 final cloud source/protocol files plus hash-matched Linux regression path override',
               historical_inputs_runs_and_papers_modified=False)
(RUN/'source_integration_receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps(receipt,indent=2))
