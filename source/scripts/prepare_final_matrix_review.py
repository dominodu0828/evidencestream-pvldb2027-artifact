"""Verify final package manifests and restore exact output bytes for local audit."""
import hashlib
import io
import json
import shutil
import tarfile
from pathlib import Path, PurePosixPath

RUN = Path(__file__).resolve().parents[1]/'runs/codex_cloud_handoff_20261123_144725_169483'
BASE = RUN/'final_matrix_received'
DEST = RUN/'final_matrix_restored'
FUNCTIONAL = RUN/'optimized_functional_received'


def safe(base, relative):
    p = PurePosixPath(relative)
    assert not p.is_absolute() and '..' not in p.parts and ':' not in relative and '\\' not in relative
    target = (base/relative).resolve()
    assert target.is_relative_to(base.resolve())
    return target


def verify(base):
    manifest = json.loads((base/'MANIFEST.json').read_bytes())
    manifest = manifest.get('files', manifest)
    assert {p.relative_to(base).as_posix() for p in base.rglob('*') if p.is_file()} == set(manifest)|{'MANIFEST.json'}
    for name, metadata in manifest.items():
        raw = safe(base,name).read_bytes()
        assert len(raw) == metadata['bytes'] and hashlib.sha256(raw).hexdigest() == metadata['sha256'], name
    return len(manifest)


outer_count = verify(BASE)
assert not DEST.exists()
archive = BASE/'optimized-functional-review.tar.xz'
with tarfile.open(fileobj=io.BytesIO(archive.read_bytes()),mode='r:xz') as tar:
    members = tar.getmembers()
    assert len(members) < 1000 and sum(m.size for m in members) < 100_000_000
    for m in members:
        target = safe(FUNCTIONAL,m.name)
        if m.isdir():
            continue
        assert m.isfile()
        target.parent.mkdir(parents=True,exist_ok=True)
        raw = tar.extractfile(m).read()
        if target.exists():
            assert target.read_bytes() == raw
        else:
            target.write_bytes(raw)
inner_count = verify(FUNCTIONAL)
shutil.copytree(BASE,DEST)
mapping = json.loads((BASE/'output-map.json').read_bytes())
assert len(mapping) == 632
for name, metadata in mapping.items():
    assert name.endswith(('/outputs.jsonl','/recovery_output.json'))
    raw = safe(BASE,metadata['payload']).read_bytes()
    assert len(raw) == metadata['bytes'] and hashlib.sha256(raw).hexdigest() == metadata['sha256']
    target = safe(DEST,name)
    assert not target.exists()
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(raw)
receipt = dict(status='PASSED',outer_content_files=outer_count,inner_content_files=inner_count,
               exact_output_files_restored=len(mapping),original_received_directories_preserved=True,
               nested_archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
               nested_archive_bytes=archive.stat().st_size)
(RUN/'final_package_manifest_review.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps(receipt,indent=2))
